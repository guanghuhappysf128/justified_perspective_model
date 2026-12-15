"""Replay archived EFP and Python GJP solutions through the native C++ executable."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/efp_comparison"))
from compare import cases, DEFAULT_DATA


def replay(solver, case, plan, status):
    process = subprocess.run([solver, "--efp", case["source"], "--replay", *plan],
                             capture_output=True, text=True, check=True, timeout=30)
    result = json.loads(process.stdout)
    if (result["running"] != status or
            (status == "SUCC" and result["goal_results"] != [True] * len(case["goals"]))):
        raise AssertionError((case["file"], plan, status, result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--native-run", type=Path, action="append", default=[],
                        help="Also replay solutions from this native wall-time run (repeatable)")
    args = parser.parse_args()
    data, solver = args.data.resolve(), args.binary.resolve(strict=True)
    tasks = cases(data)
    rich = json.loads((data / "efp-timeout-diagnosis/witnesses/rich-coin-witnesses.json").read_text())
    witnesses = {case["source_sha256"]: case["plan"] for case in rich["cases"]}
    total = 0
    for case in tasks:
        plans = []
        key = case["suite"] + "--" + case["file"][:-4].replace("/", "--")
        for backend in ("efp", "gjp"):
            archive = data / "efp-wall-60s/records" / f"{key}--{backend}.json"
            record = json.loads(archive.read_text())
            if record["sha256"] != case["sha256"]:
                raise ValueError(f"Source checksum mismatch for {archive}")
            if record["search"]["status"] == "solved":
                plans.append(record["search"]["plan"])
        if case["sha256"] in witnesses:
            plans.append(witnesses[case["sha256"]])
        for directory in args.native_run:
            record = json.loads((directory / "records" / f"{key}.json").read_text())
            if record["sha256"] != case["sha256"]:
                raise ValueError(f"Source checksum mismatch in {directory} for {key}")
            if record["search"]["status"] == "solved":
                plans.append(record["search"]["plan"])
        if not plans:
            raise ValueError(f"Missing witness for {key}")
        for plan in plans:
            replay(solver, case, plan, "SUCC")
        replay(solver, case, [], "INVALID")
        total += len(plans)
    print(f"{total} witness replays passed across {len(tasks)} original inputs; all rejected empty plans.")


if __name__ == "__main__":
    main()
