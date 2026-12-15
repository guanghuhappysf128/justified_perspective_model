"""Run the fast GJP/EFP cohort with matching compiler optimization and sandbox launchers."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import time

from compare import digest, write_json
import long_efp
from paired_native import certified


def read(path):
    return json.loads(path.read_text())


def memory_stats():
    keys = {"pswpin", "pswpout", "oom_kill"}
    return {key:int(value) for key, value in (row.split() for row in
            Path("/proc/vmstat").read_text().splitlines()) if key in keys}


def run(args):
    data = args.data.resolve()
    common = data / "efp-runtime"
    directory = args.output.resolve()
    paired = data / "gjp-efp-paired"
    os.sched_setaffinity(0, {args.cpu})
    extra = {}
    if args.minimum_primary_wall is None:
        inputs = read(paired / "cohort.json")["eligible"]
    else:
        gp, ep = data/"gjp-coin-summary-3600s-16g/records", data/"efp-3600s-16g/records"
        for path in sorted(ep.glob("*.json")):
            e = read(path)
            if not certified(e) or e["search"]["wall_s"] < args.minimum_primary_wall:
                continue
            suffix = "dc" if e["method"] == "bfs" else ""
            g = read(gp/(path.stem+suffix+".json"))
            if not certified(g) or g["sha256"] != e["sha256"]:
                raise ValueError("GJP primary validation mismatch: " + path.stem)
            extra[path.stem] = dict(key=path.stem, domain=e["domain"], file=e["file"], suite=e["suite"],
                                    method=e["method"], source_sha256=e["sha256"], gjp=g["search"], efp=e["search"])
        inputs = list(extra)
    if not inputs:
        raise ValueError("No eligible matched pairs")
    source = common / "run-efp"
    wrapper = source.read_text()
    if wrapper.count('/efp /instance.txt "$@"') != 1:
        raise ValueError("unexpected stock wrapper")
    if digest(common / "efp.out") != read(common / "build-info.json")["executable_sha256"]:
        raise ValueError("Stock EFP binary changed")
    meta = dict(gjp=digest(args.gjp), efp=digest(common/"efp.out"), cpu=args.cpu, seconds=3600, gib=16,
                repeats=3, wrapper=digest(source), harness=digest(Path(__file__)),
                optimization="both GNU 13.3.0 -O1, GJP additionally -DNDEBUG")
    if args.minimum_primary_wall is not None:
        meta["minimum_primary_wall"] = args.minimum_primary_wall
    manifest = directory / "metadata.json"
    if manifest.exists() and read(manifest) != meta:
        raise ValueError("Frozen experiment configuration differs")
    write_json(manifest, meta)
    for label, binary in (("gjp", args.gjp),("efp", common / "efp.out")):
        folder = directory / label
        folder.mkdir(exist_ok=True)
        frozen = folder / "efp.out"
        if not frozen.exists():
            shutil.copy2(binary, frozen)
        if digest(frozen) != meta[label]:
            raise ValueError("Frozen executable changed")
        if not (folder / "deps").exists():
            (folder / "deps").symlink_to(common / "deps", target_is_directory=True)
        script = folder / "run"
        script.write_text(wrapper if label == "efp" else wrapper.replace('/efp /instance.txt "$@"',
                                                                        '/efp --efp /instance.txt "$@"'))
        script.chmod(0o755)
    write_json(directory / "cohort.json", dict(eligible=inputs))
    before = memory_stats()
    for trial in range(3):
        offset = len(inputs) * trial // 3
        for index, key in enumerate(inputs[offset:] + inputs[:offset]):
            resultfile = directory / "records" / f"{key}--r{trial+1}.json"
            if resultfile.exists():
                continue
            primary = extra[key] if extra else read(paired / "records" / f"{key}--r1.json")
            source = Path(primary["efp"]["command"][5])
            if digest(source) != primary["source_sha256"]:
                raise ValueError("Input checksum differs: " + key)
            order = ["efp", "gjp"] if (index+offset+trial)%2==0 else ["gjp", "efp"]
            result = {k:primary[k] for k in ("key","domain","file","suite","method","source_sha256")}
            result.update(trial=trial+1, order=order, before=memory_stats(), started=time.time())
            for label in order:
                log = directory / "logs" / f"{key}--r{trial+1}--{label}.log"
                runtime = directory / label / "run"
                if label == "gjp":
                    mode = "bfsdc" if primary["method"] == "bfs" else "greedy"
                    command = [runtime, source, "--search", mode, "--coin-summary",
                               "--timeout", "3600", "--memory-mib", "16384"]
                    rec, text = long_efp.run_limited(command, log, 3600, 16)
                    if rec["exit_code"] or "status" in rec:
                        raise ValueError(str(rec))
                    rec.update(json.loads(text))
                    rec["status"] = "solved" if rec["running"] == "SUCC" else "error"
                else:
                    rec = long_efp.search(dict(source=str(source)), primary["method"], runtime, log, 3600, 16)
                    text = log.read_text()
                    for prefix, field in [("Initial Built in ", "initial_s"),("completed the search in ", "search_time")]:
                        rec[field] = float(re.search(prefix + r"([\d.eE+\-]+)", text)[1])
                if (rec["status"] != "solved" or rec["plan"] != primary[label]["plan"]
                        or rec["expanded"] != primary[label]["expanded"]):
                    raise ValueError(f"Mismatch with certified plan or expansion count: {key}/{label}")
                result[label] = rec
            result["after"] = memory_stats()
            write_json(resultfile, result)
    write_json(directory / "complete.json", dict(eligible=len(inputs), before=before,
                after=memory_stats(), records=len(list((directory/"records").glob("*.json")))))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--data", type=Path, default=Path("../results"))
    p.add_argument("--gjp", type=Path, default=Path("cpp/build-coin-fair-o1/jpm_cpp_solver"))
    p.add_argument("--cpu", type=int, default=14)
    p.add_argument("--minimum-primary-wall", type=float,
                   help="Separate follow-up on dual-validated EFP searches at or above this wall time in seconds")
    args = p.parse_args()
    for folder in ("records","logs"):
        (args.output/folder).mkdir(parents=True, exist_ok=True)
    with (args.output/"run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)
