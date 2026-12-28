"""End-to-end checks for the standalone solver. Uses only the standard library."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
BINARY = Path(sys.argv[1]).resolve() if __name__ == "__main__" else ROOT / "cpp/build/jpm_cpp_solver"
COIN = ROOT / "benchmarks/coin"


def invoke(folder, *args, check=True):
    return subprocess.run(
        [BINARY, "-d", folder / "domain.pddl", "-p", folder / "problem_01.pddl",
         "--timeout", "5", *args], text=True, capture_output=True, check=check, timeout=12)


class NativeCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        usage = subprocess.check_output([BINARY, "--help"], text=True)
        cls.algorithms = usage.split("Individual search:")[1].splitlines()[0].split()

    def test_search_and_replay(self):
        for name in self.algorithms:
            with self.subTest(name=name):
                result = json.loads(invoke(COIN, "-s", name).stdout)
                self.assertEqual(result["jp_model"], "revised")
                self.assertEqual(result["running"], "SUCC")
                replay = json.loads(invoke(COIN, "--replay", *result["plan"]).stdout)
                self.assertTrue(replay["valid"])
                self.assertEqual(replay["plan_cost"], result["plan_cost"])
        legacy = json.loads(invoke(COIN, "--jp-model", "legacy", "--replay", "peek a").stdout)
        self.assertEqual(legacy["jp_model"], "legacy")
        self.assertTrue(legacy["valid"])

    def test_gossip_fallback(self):
        gossip = ROOT / "benchmarks/gossip4"
        auto = json.loads(invoke(gossip, "--replay").stdout)
        self.assertEqual(auto["jp_model"], "legacy")
        rejected = invoke(gossip, "--jp-model", "revised", "--replay", check=False)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("Use --jp-model legacy", json.loads(rejected.stdout)["reason"])

    def test_peek_and_return_survive_duplicate_pruning(self):
        if "bfsdc" not in self.algorithms:
            self.skipTest("bfsdc disabled at build time")
        # Only B may return. A must learn the value after B has stopped peeking.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "visibility.json").write_bytes((COIN / "visibility.json").read_bytes())
            domain = (COIN / "domain.pddl").read_text().split("(:action turn_coin")[0]
            precondition = "(= (peeking ?i) 't')"
            domain = domain.replace(precondition, precondition + " (= (peeking b) 't')")
            (folder / "domain.pddl").write_text(domain + ")")
            problem = (COIN / "problem_01.pddl").read_text().replace("+ b [a]", "+ b [a] + b [b]")
            (folder / "problem_01.pddl").write_text(problem)
            result = json.loads(invoke(folder, "-s", "bfsdc").stdout)
            self.assertEqual(result["plan"], ["peek b", "return b", "peek a"])
            self.assertEqual(result["plan_cost"], 3)
            self.assertTrue(json.loads(invoke(folder, "--replay", *result["plan"]).stdout)["valid"])


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
