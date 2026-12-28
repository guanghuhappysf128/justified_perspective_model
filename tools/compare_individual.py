"""Compare individual JP modes on all packaged benchmarks. Run on Linux for peak RSS."""
import argparse
import json
import logging
import multiprocessing
import resource
import subprocess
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


def run_native(job):
    path, requested, seconds, gib, solver = job
    row = dict(path=str(path), requested=requested, seconds=seconds, gib=gib)
    command = [str(solver), "-s", "bfsdc", "-d", ROOT / path.parent / "domain.pddl",
               "-p", ROOT / path, "--jp-model", requested, "--timeout", str(seconds),
               "--memory-mib", str(gib * 1024)]
    try:
        proc = subprocess.run(["/usr/bin/time", "-f", "%M", *command],
                              capture_output=True, text=True, timeout=seconds + 30)
        result = json.loads(proc.stdout)
        if result["running"] == "ERROR":
            raise RuntimeError(result["reason"])
        row.update(status=result["running"], model=result.get("jp_model"),
                   elapsed=result.get("search_time"), expanded=result.get("expanded"),
                   rss_kib=int(proc.stderr.splitlines()[-1]), plan=result["plan"])
        if result["running"] == "SUCC":
            replay = json.loads(subprocess.check_output(
                [*command, "--replay", *result["plan"]], timeout=seconds + 30))
            row.update(length=result["path_length"], cost=result["plan_cost"],
                       validated=replay["valid"] and replay["plan_cost"] == result["plan_cost"])
            if requested == "auto":
                logging.disable(logging.CRITICAL)
                mode, problem = load_problem(path, requested)
                python = bfsdc([], "bfsdc").validating(result["plan"], problem, seconds, gib)
                row["python_validated"] = (mode == row["model"] and python["solvable"]
                                           and python["plan_cost"] == row["cost"])
    except Exception:
        row.update(status="ERROR", error=traceback.format_exc())
    return row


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
    parser.add_argument("--native", type=Path, help="C++ solver to compare (requires GNU time)")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    jobs = [(p, mode, args.seconds, args.gib) for p in problems() for mode in ("legacy", "auto")]
    if args.native:
        jobs = [(*job, args.native.resolve()) for job in jobs]
    failed = False
    with args.output.open("w") as out, multiprocessing.Pool(args.workers, maxtasksperchild=1) as pool:
        for row in pool.imap_unordered(run_native if args.native else run, jobs):
            print(json.dumps(row), file=out, flush=True)
            if (row["status"] == "ERROR" or row.get("validated") is False
                    or row.get("python_validated") is False):
                print(row["path"], row["requested"], row.get("error", "invalid plan"), file=sys.stderr)
                failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
