"""Compare individual JP modes on all packaged benchmarks. Run on Linux for peak RSS."""
import argparse
import json
import logging
import multiprocessing
import resource
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jp"))

from instance_runner import load_module_from_path, observation_path, select_model
from pddl_model import Problem
from pddl_parser import PDDLParser
from search_algorithms.bfsdc import bfsdc


def problems():
    for base in ("benchmarks", "converted_from_epddl", "heterogeneous_benchmarks"):
        for path in sorted((ROOT / base).glob("*/*.pddl")):
            if path.name != "domain.pddl":
                yield path.relative_to(ROOT)


def load_problem(path, requested):
    path = ROOT / path
    folder = path.parent
    external = load_module_from_path(observation_path(folder)).ExternalFunction([])
    mode, model = select_model(requested, external)
    parsed = PDDLParser([]).run(folder / "domain.pddl", path)
    _, _, entities, types, schemas, actions, rules, functions, initial, goals, nesting = parsed
    jp = model([], entities, functions, schemas, types, external, nesting)
    problem = Problem(entities, types, schemas, actions, rules, functions, initial, goals,
                      jp, external, handlers=[])
    return mode, problem


def run(job):
    path, requested, seconds, gib = job
    logging.disable(logging.CRITICAL)
    row = dict(path=str(path), requested=requested, seconds=seconds, gib=gib)
    try:
        row["model"], problem = load_problem(path, requested)
        solver = bfsdc([], "bfsdc")
        start = time.perf_counter()
        result = solver.searching(problem, seconds, gib)
        row.update(elapsed=time.perf_counter() - start, expanded=solver.expanded,
                   rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                   status=result.get("running", "EXHAUSTED"), plan=result.get("plan", []))
        if result["solvable"]:
            replay = bfsdc([], "bfsdc").validating(result["plan"], problem, seconds, gib)
            row.update(length=result["path_length"], cost=result["plan_cost"],
                       validated=replay["solvable"] and replay["plan_cost"] == result["plan_cost"])
    except Exception:
        row.update(status="ERROR", error=traceback.format_exc())
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--gib", type=int, default=1)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    jobs = [(p, mode, args.seconds, args.gib) for p in problems() for mode in ("legacy", "auto")]
    failed = False
    with args.output.open("w") as out, multiprocessing.Pool(args.workers, maxtasksperchild=1) as pool:
        for row in pool.imap_unordered(run, jobs):
            print(json.dumps(row), file=out, flush=True)
            if row["status"] == "ERROR" or row.get("validated") is False:
                print(row["path"], row["requested"], row.get("error", "invalid plan"), file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
