#!/usr/bin/env python3
"""Replay the SoCS 2026 group plans and optionally run depth-limited BFS.

The *_table cases use the six differing goals in the paper. Check that the
archived plan remains legal but misses the final goal, then replay a new
witness. Each benchmark's socs2026.json preserves the original search metrics.
"""

import argparse
import json
import logging
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jp"))

from instance_runner import load_problem
from search_algorithms.bfs import bfs
from search_algorithms.bfsdc import bfsdc


# These witnesses were constructed for the printed goals. A public lie gives
# agents who miss later announcements a false prior value instead of UNKNOWN.
TRUTH_IN_TWO_ROOMS = ["lying a", "move_right b", "sharing a", "move_right a", "sharing a"]
TABLE_WITNESSES = {
    "N5_table": ["single_peek a", "subtraction1 c", "return a", "single_peek b", "subtraction1 c"],
    "N6_table": ["single_peek a", "return a", "subtraction1 c", "single_peek b"],
    "G4_table": TRUTH_IN_TWO_ROOMS,
    "G5_table": TRUTH_IN_TWO_ROOMS + ["move_left b", "sharing_truth b a"],
    "G8_table": TRUTH_IN_TWO_ROOMS,
    "G9_table": ["lying a", "move_right b", "sharing a", "move_right c", "sharing_truth c a"],
}
ALGORITHMS = {"bfs": bfs, "bfsdc": bfsdc}
HANDLERS = [logging.NullHandler()]


def load_cases():
    cases = {}
    for domain in ("group_number", "group_grapevine"):
        folder = ROOT / "benchmarks" / domain
        source = json.loads((folder / "socs2026.json").read_text())
        for label, run in source["cases"].items():
            cases[label] = (folder, run)
    for label in TABLE_WITNESSES:
        cases[label] = cases[label.removesuffix("_table")]
    return cases


def run_case(label, folder, archive, options):
    def problem():
        # A fresh model keeps search and replay counts and caches independent.
        return load_problem(
            str(folder / "domain.pddl"),
            str(folder / f"problem_{label.lower()}.pddl"),
            str(folder / f"{folder.name}.py"),
            HANDLERS,
        )

    def replay(plan):
        return bfsdc(HANDLERS, "bfsdc").validating(
            plan, problem(), options.timeout_seconds, options.memory_gb
        )

    plan = [action.replace("-", " ") for action in archive["plan"]]
    result = replay(plan)
    expected_valid = label not in TABLE_WITNESSES
    passed = result["valid"] is expected_valid and "goal_results" in result
    record = {
        "case": label,
        "socs_reference": archive,
        "replay": result,
        "expected_valid": expected_valid,
        "passed": passed,
    }
    values = ", ".join(result.get("goal_values", {}).values())
    print(f"{label:9} archive {result['running']:11} {values}", flush=True)
    witness = TABLE_WITNESSES.get(label, plan)
    if not expected_valid:
        validation = replay(witness)
        record["witness_replay"] = validation
        record["passed"] = passed and validation["valid"] is True
        values = ", ".join(validation.get("goal_values", {}).values())
        print(f"{label:9} witness {validation['running']:11} {values}", flush=True)

    if options.search:
        depth = len(witness) if options.max_depth is None else options.max_depth
        search_problem = problem()
        algorithm = ALGORITHMS[options.algorithm](HANDLERS, options.algorithm)
        started = time.perf_counter()
        search = algorithm.searching(
            search_problem, options.timeout_seconds, options.memory_gb, max_depth=depth
        )
        search["search_time"] = time.perf_counter() - started
        search["algorithm"] = options.algorithm
        record["search"] = search
        print(
            f"{label:9} search {search['running']:11} depth={depth} "
            f"generated={search['generated']} length={search['path_length']} "
            f"time={search['search_time']:.3f}s",
            flush=True,
        )
        if search["solvable"]:
            validation = replay(search["plan"])
            record["search_replay"] = validation
            record["passed"] = record["passed"] and validation["valid"] is True
        elif search["running"] in ("TIMEOUT", "MEMORYOUT"):
            record["passed"] = False
        elif depth >= len(witness):
            record["passed"] = False
    return record


def main():
    cases = load_cases()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=cases, action="append",
                        help="Exact case ID. Repeat for additional cases.")
    parser.add_argument("--variant", choices=("socs", "table", "all"), default="all")
    parser.add_argument("--search", action="store_true",
                        help="Search and replay any returned plan.")
    parser.add_argument("--algorithm", choices=ALGORITHMS, default="bfsdc",
                        help="Use bfsdc for duplicate checking or bfs for the unpruned reference.")
    parser.add_argument("--max-depth", type=int,
                        help="Defaults to the archived plan or table witness length.")
    parser.add_argument("--timeout-seconds", type=int, default=600,
                        help="Per-search or replay time limit in seconds (default 600).")
    parser.add_argument("--memory-gb", type=int, default=4, help="Memory limit in GiB.")
    parser.add_argument("--json-out", type=Path, help="Write results, plans, and metrics.")
    options = parser.parse_args()
    if options.max_depth is not None and (not options.search or options.max_depth < 0):
        parser.error("--max-depth requires --search and a nonnegative integer")
    if options.timeout_seconds <= 0 or options.memory_gb <= 0:
        parser.error("Time and memory limits must be positive")

    records = []
    for label in options.case or cases:
        variant = "table" if label.endswith("_table") else "socs"
        if options.variant in (variant, "all"):
            records.append(run_case(label, *cases[label], options))
    if not records:
        parser.error("No matching group benchmark")
    passed = sum(record["passed"] for record in records)
    print(f"{passed}/{len(records)} cases met their replay and search expectations.")
    if options.json_out:
        options.json_out.parent.mkdir(exist_ok=True, parents=True)
        options.json_out.write_text(json.dumps(records, indent=2) + "\n")
    return int(passed != len(records))


if __name__ == "__main__":
    sys.exit(main())
