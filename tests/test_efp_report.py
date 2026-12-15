import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.efp_comparison.report import write_report


class PairedReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run = Path(temporary.name)
        (self.run / "records").mkdir()
        (self.run / "metadata.json").write_text(json.dumps({
            "timeout_s": 60, "memory_gib": 2, "cpus": [0, 1], "reps": 1,
        }))

    def put(self, name, planner, wall, replay="valid", search="solved", trial=1):
        validations = {"efp": {"status": "valid"}, "gjp": {"status": replay}}
        row = {
            "suite": "ICAPS20", "domain": "cc", "file": f"CC/{name}",
            "planner": planner, "cpu": 0,
            "search": {"status": search, "wall_s": wall, "plan": [] if search == "solved" else None},
            "replay": validations if search == "solved" else {},
        }
        if search != "solved":
            del row["search"]["plan"]
        directory = self.run if trial == 1 else self.run / f"repeat-{trial}"
        (directory / "records").mkdir(parents=True, exist_ok=True)
        (directory / "records" / f"{name}-{planner}.json").write_text(json.dumps(row))

    def test_medians_and_ratios_use_only_strict_pairs(self):
        for name, efp, gjp in [("p2", 1, 5), ("p3", 10, 30), ("p10", 100, 1)]:
            self.put(name, "efp", efp)
            self.put(name, "gjp", gjp)
        self.put("partial", "efp", 2)
        self.put("partial", "gjp", 60, replay="timeout")
        self.put("missing", "efp", 60, search="timeout")
        report = write_report(self.run).read_text()
        results = json.loads((self.run / "results.json").read_text())
        total = results["summary"][-1]
        self.assertEqual(total["both_valid"], 3)
        self.assertEqual(total["efp"]["solved"], 4)
        self.assertEqual(total["gjp"]["validated"], 3)
        self.assertEqual(total["efp"]["paired_median_wall_s"], 10)
        self.assertEqual(total["gjp"]["paired_median_wall_s"], 5)
        self.assertEqual(total["median_gjp_over_efp"], 3)
        self.assertIn("valid / timeout", report)
        self.assertIn("| missing |", report)
        self.assertLess(report.index("`CC/p2`"), report.index("`CC/p10`"))
        self.assertIn("| **deep** | **All domains** | 0 |", report)

    def test_empty_run_and_duplicate_records(self):
        write_report(self.run)
        data = json.loads((self.run / "results.json").read_text())
        self.assertEqual(data["summary"][-1]["instances"], 0)
        self.assertIsNone(data["summary"][-1]["median_gjp_over_efp"])
        self.put("p2", "efp", 0)
        self.put("p2", "gjp", 1)
        write_report(self.run)
        data = json.loads((self.run / "results.json").read_text())
        self.assertIsNone(data["summary"][-1]["median_gjp_over_efp"])
        first = self.run / "records" / "p2-efp.json"
        first.with_name("duplicate.json").write_bytes(first.read_bytes())
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            write_report(self.run)

    def test_repeated_times_require_all_replays_in_all_three_trials(self):
        times = {"p1": [(1, 30), (100, 20), (10, 1)], "p2": [(2, 16), (2, 16), (9, 9)]}
        for trial in (1, 2, 3):
            for name, series in times.items():
                efp, gjp = series[trial - 1]
                self.put(name, "efp", efp, trial=trial)
                self.put(name, "gjp", gjp, trial=trial)
            for planner in ("efp", "gjp"):
                if (trial, planner) != (3, "efp"):
                    self.put("lost", planner, 10, trial=trial)
                replay = "invalid" if (trial, planner) == (2, "gjp") else "valid"
                self.put("bad", planner, 10, replay=replay, trial=trial)
                search = "timeout" if (trial, planner) == (1, "efp") else "solved"
                self.put("ineligible", planner, 10, search=search, trial=trial)
        report = write_report(self.run).read_text()
        result = json.loads((self.run / "results.json").read_text())
        self.assertEqual(result["summary"][-1]["instances"], 5)
        self.assertEqual(result["summary"][-1]["both_valid"], 4)
        total = result["repeated_summary"][-1]
        self.assertEqual((total["eligible"], total["complete"], total["omitted"]), (4, 2, 2))
        self.assertEqual(total["median_wall_s"], {"efp": 6, "gjp": 18})
        self.assertEqual(total["median_gjp_over_efp"], 5)
        cases = {item["file"]: item for item in result["repeated_instances"]}
        self.assertEqual(cases["CC/p1"]["median_wall_s"], {"efp": 10, "gjp": 20})
        self.assertIsNone(cases["CC/bad"]["gjp_over_efp"])
        self.assertNotIn("CC/ineligible", cases)
        self.assertIn("Trial 3 (EFP candidate) — missing record", report)
        self.assertIn("Trial 2 (GJP candidate) — GJP replay invalid", report)
        self.assertEqual(result["repeated_summary"][0]["domain"], "cc")
        self.assertEqual(result["repeated_summary"][-2]["eligible"], 0)

    def test_repeat_section_only_when_both_directories_exist(self):
        (self.run / "repeat-2" / "records").mkdir(parents=True)
        self.assertNotIn("Three-trial", write_report(self.run).read_text())
        (self.run / "repeat-3" / "records").mkdir(parents=True)
        self.assertIn("Three-trial", write_report(self.run).read_text())
        result = json.loads((self.run / "results.json").read_text())
        self.assertEqual(result["repeated_summary"][-1]["complete"], 0)
        self.assertIsNone(result["repeated_summary"][-1]["median_gjp_over_efp"])

    def test_extended_replays_do_not_change_original_coverage_or_repeat_eligibility(self):
        metadata = self.run / "metadata.json"
        settings = json.loads(metadata.read_text())
        metadata.write_text(json.dumps({**settings, "cpu_model": "Example CPU", "platform": "WSL2"}))
        self.put("p1", "gjp", 1)
        parent_path = self.run / "records" / "p1-gjp.json"
        parent = json.loads(parent_path.read_text())
        parent.update(sha256="a" * 64)
        parent["replay"]["efp"] = {"status": "timeout", "wall_s": 60.1}
        parent_path.write_text(json.dumps(parent))
        self.put("p1", "efp", 2)
        for number in (2, 3):
            (self.run / f"repeat-{number}" / "records").mkdir(parents=True)
        directory = self.run / "extended-replays"
        directory.mkdir()
        record = {
            "parent_record": parent_path.name,
            "parent_record_sha256": hashlib.sha256(parent_path.read_bytes()).hexdigest(),
            "source_sha256": parent["sha256"], "plan": [], "cpu": 0, "seconds": 300,
            "memory_gib": 16, "native_replay": {"status": "valid", "wall_s": 159.3},
        }
        extended_path = directory / "p1.json"
        extended_path.write_text(json.dumps(record))
        report = write_report(self.run).read_text()
        result = json.loads((self.run / "results.json").read_text())
        self.assertEqual(result["summary"][-1]["both_valid"], 0)
        self.assertEqual(result["repeated_summary"][-1]["eligible"], 0)
        self.assertEqual(result["extended_replays"][0]["primary_native_replay"]["status"], "timeout")
        self.assertEqual(result["extended_replays"][0]["native_replay"]["status"], "valid")
        self.assertIn("timeout | 60.1 | 300 | 16 | valid | 159.3", report)
        self.assertIn("Example CPU", report)
        self.assertIn("WSL2", report)
        record["plan"] = ["move"]
        extended_path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, "plan differs"):
            write_report(self.run)
        parent_path.write_text(json.dumps(parent, indent=2))
        with self.assertRaisesRegex(ValueError, "checksum differs"):
            write_report(self.run)


if __name__ == "__main__":
    unittest.main()
