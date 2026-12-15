"""Audit original ICAPS20 files and compare native GJP and stock EFP on the expanded cohort."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from compare import DEFAULT_DATA, cases, digest, write_json
from extended_native import native
from long_efp import search, validate


def inventory(data):
    selected = cases(data)
    primary = {(c["suite"], c["file"]) for c in selected}
    additions = []
    for path in sorted((data / "efp-source").rglob("*.txt")):
        rel = path.relative_to(data / "efp-source")
        if ("ICAPS20", str(rel)) in primary:
            continue
        additions.append(dict(suite="ICAPS20", domain=rel.parts[0], file=str(rel),
                              source=str(path), sha256=digest(path)))
    return selected, additions


def header(path):
    found = re.search(r"(?im)^%+\s*Executed actions\s*:\s*([^%\n]+)", path.read_text())
    return re.findall(r"[\w-]+", found.group(1)) if found else None


def main(reserved_jobs=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--audit", action="store_true")
    p.add_argument("--check-headers", action="store_true", help="Also check any published header plan in EFP")
    p.add_argument("--cpu", type=int, required=True)
    p.add_argument("--binary", type=Path, default=Path("cpp/build/jpm_cpp_solver"))
    p.add_argument("--engine", choices=["gjp", "efp"], default="gjp")
    p.add_argument("--primary-only", action="store_true")
    p.add_argument("--bisimulation", choices=["FB","PT"])
    p.add_argument("--representation", choices=["POSS","KRIPKE","KRIPKE_OPT"])
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--gib", type=int, default=16)
    p.add_argument("--families", nargs="+")
    p.add_argument("--files", nargs="+", help="Search only these exact suite-relative source paths")
    p.add_argument("--skip-families", nargs="+", default=[])
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--pilot", type=Path, help="Prioritize searches that solved in a pilot")
    p.add_argument("--only-pilot-solves", action="store_true")
    p.add_argument("--only-pilot-failures", action="store_true")
    p.add_argument("--reverse", action="store_true")
    p.add_argument("--wait-for", type=Path, help="Start after a preceding worker writes its final record")
    args = p.parse_args()
    os.sched_setaffinity(0, {args.cpu})
    if args.wait_for:
        import time
        while not args.wait_for.exists():
            time.sleep(5)
    data, out, solver = args.data.resolve(), args.output.resolve(), args.binary.resolve()
    original, additions = inventory(data)
    tasks = original + additions if args.audit else (original if args.primary_only else additions)
    if (args.bisimulation or args.representation) and args.engine != "efp":
        p.error("EFP representation and bisimulation options require --engine efp")
    for d in ("records", "search", "logs", "locks", "replays"):
        (out / d).mkdir(parents=True, exist_ok=True)
    runtime = data / "efp-runtime/run-efp"
    build = digest(solver)
    efp_build = digest(runtime.parent / "efp.out")
    if not args.audit:
        manifest = dict(seconds=args.seconds, gib=args.gib, engine=args.engine, native_sha256=build,
                        efp_sha256=efp_build, launcher_sha256=digest(runtime), bisimulation=args.bisimulation,
                        inputs={c["suite"]+"/"+c["file"]:c["sha256"] for c in tasks})
        if args.representation: manifest["representation"]=args.representation
        path = out / ("manifest-"+args.engine+".json")
        with (out / "locks" / path.name).open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.exists() and json.loads(path.read_text()) != manifest:
                raise ValueError(f"Use a separate output directory for the changed configuration: {path}")
            write_json(path,manifest)
    if args.audit:
        report = []
        for c in tasks:
            if args.families and c["file"].split("/")[0] not in args.families:
                continue
            plan = header(Path(c["source"]))
            completed = subprocess.run([solver, "--efp", c["source"], "--replay", *(plan or [])],
                                       capture_output=True, text=True, timeout=20)
            try:
                evidence = json.loads(completed.stdout)
            except ValueError:
                evidence = {"error": completed.stderr.strip() or completed.stdout.strip()}
            result = dict(**c, header=plan, result=evidence)
            if args.check_headers and plan:
                log = out / "logs" / (c["suite"]+"--"+c["file"].replace("/","--")+".log")
                result["stock_efp"] = validate(c,"efp",plan,runtime,solver,log,args.seconds,args.gib)
            report.append(result)
        write_json(out / "inventory.json", report)
        return
    tasks.sort(key=lambda c: (c["file"].startswith("CC/CC_2_4_4/"), c["file"]))
    jobs = [(c,method) for c in tasks for method in ("bfs","greedy")]
    def taskkey(c, method):
        return f'{args.engine}--{c["file"][:-4].replace("/", "--")}--{method}'
    def prior(job):
        if not args.pilot: return (0,0.)
        path = args.pilot / "records" / (taskkey(*job)+".json")
        if not path.exists(): return (2,0.)
        result = json.loads(path.read_text())
        replay = result.get("replay",{}).values()
        if result["search"]["status"] != "solved" or any(r["status"]!="valid" for r in replay):
            return (1, result["search"]["wall_s"])
        return (0, result["search"]["wall_s"])
    jobs.sort(key=prior,reverse=args.reverse)
    for c,method in jobs:
        family = c["file"].split("/")[0]
        if family in args.skip_families or (args.families and family not in args.families):
            continue
        if args.files and c["file"] not in args.files:
            continue
        if args.only_pilot_solves and prior((c,method))[0]: continue
        if args.only_pilot_failures and prior((c,method))[0]!=1: continue
        key = taskkey(c,method)
        dest = out / "records" / (key + ".json")
        if reserved_jobs is not None and key not in reserved_jobs:
            continue
        # A coordinator can claim an exact subset before an overlapping
        # worker resumes. dup shares its open-file description and flock.
        held = (os.fdopen(os.dup(reserved_jobs[key].fileno()), "a+") if reserved_jobs is not None
                else (out / "locks" / key).open("a+"))
        with held as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            if dest.exists():
                continue
            def log(stage):
                return out / "logs" / (key + "." + stage + ".log")
            print("START", key, flush=True)
            opts = (args.seconds, args.gib)
            alg = "bfsdc" if method == "bfs" else "greedy"
            searchfile = out / "search" / (key + ".json")
            if searchfile.exists():
                record = json.loads(searchfile.read_text())
            elif args.engine == "gjp":
                record = native(solver, c, alg, log("search"), *opts, coin_summary=True)
            else:
                record = search(c, method, runtime, log("search"), *opts, bisimulation=args.bisimulation,
                                representation=args.representation)
            write_json(searchfile, record)
            replay = {}
            if record["status"] == "solved":
                plan = record["plan"]
                plan_id = hashlib.sha256(json.dumps([c["sha256"],plan]).encode()).hexdigest()
                for verifier in ("cpp", "efp"):
                    sfx = build if verifier=="cpp" else efp_build
                    cache = out / "replays" / f"{plan_id}-{verifier}-{sfx}.json"
                    with (out / "locks" / cache.name).open("a+") as gate:
                        fcntl.flock(gate, fcntl.LOCK_EX)
                        if cache.exists():
                            replay[verifier] = json.loads(cache.read_text())
                        else:
                            replay[verifier] = validate(c,verifier,plan,runtime,solver,log(verifier),*opts)
                            write_json(cache,replay[verifier])
                if args.representation and args.representation!="POSS":
                    replay[args.representation]=validate(c,"efp",plan,runtime,solver,log(args.representation),
                                                          *opts,representation=args.representation)
            write_json(dest,dict(**c, planner=args.engine, method=method, search=record, replay=replay,
                                 cpu=args.cpu, seconds=args.seconds, gib=args.gib, native_sha256=build))
            print("DONE", key,record["status"],round(record["wall_s"],3),
                  [r["status"] for r in replay.values()], flush=True)


if __name__ == "__main__":
    main()
