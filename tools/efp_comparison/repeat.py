"""Repeat the primary run's jointly cross-validated pairs on their original CPUs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import platform
import sys

import compare


PLANNERS = ("efp", "gjp")
# Reconstructed from the primary build's setup_efp.py and verified Ubuntu
# bubblewrap package respectively. Neither executable was hashed by compare.py.
LAUNCHER = {
    "run-efp": "4a3a4f952dd3126e1c03a817569e438a5b70f4aa1557f5ce61f825ca23f4caea",
    "deps/usr/bin/bwrap": "e318903862396f96de3df57264e0158682b952fd3fb53ac23d876413e7b30f71",
}


def read(path):
    return json.loads(path.read_text())


def verify_files(meta, data):
    files = {p.relative_to(compare.ROOT).as_posix() for p in (compare.ROOT / "jp").rglob("*.py")}
    files.update("tools/efp_comparison/" + name for name in
                 ("assembly.py", "cc.py", "coin.py", "compare.py", "worker.py", "setup_efp.py"))
    pinned = {k: v for k, v in meta["implementation_sha256"].items()
              if k not in ("tools/efp_comparison/report.py", "tools/efp_comparison/repeat.py")}
    if files != set(pinned):
        raise ValueError("Primary planner source inventory differs")
    for name, expected in pinned.items():
        if compare.digest(compare.ROOT / name) != expected:
            raise ValueError(f"Primary planner source changed: {name}")
    if compare.cases(data) != meta["cases"]:
        raise ValueError("Primary input files, hashes, goal declarations or case order changed")
    rt = data / "efp-runtime"
    if read(rt / "build-info.json") != meta["efp_build"]:
        raise ValueError("Native EFP build metadata changed")
    for name, expected in {**LAUNCHER, "efp.out": meta["efp_build"]["executable_sha256"]}.items():
        if compare.digest(rt / name) != expected:
            raise ValueError(f"Native EFP component changed: {name}")
    if sys.version != meta["python"] or platform.platform() != meta["platform"]:
        raise ValueError("Python version or platform differs from primary measurements")
    if not set(meta["cpus"]) <= os.sched_getaffinity(0):
        raise ValueError("Original CPUs unavailable")


def validated(record):
    return (record["search"]["status"] == "solved" and isinstance(record["search"]["plan"], list)
            and all(record["replay"].get(p, {}).get("status") == "valid" for p in PLANNERS))


def pair_records(directory, case, cpu):
    key = case["suite"] + "--" + case["file"][:-4].replace("/", "--")
    for planner in PLANNERS:
        record = read(directory / f"{key}--{planner}.json")
        if record["cpu"] != cpu or record["planner"] != planner or any(
                record[k] != case[k] for k in case):
            raise ValueError(f"Unexpected CPU or case identity in {key}--{planner}")
        if planner == "gjp" and record["search"]["command"][3] != sys.executable:
            raise ValueError("Use the Python interpreter recorded by the primary run")
        yield record


def run(primary):
    meta = read(primary / "metadata.json")
    expected = 2 * len(meta["cases"])
    if expected != 64 or len(list((primary / "records").glob("*.json"))) != expected:
        raise ValueError("All 64 primary coverage records must exist before starting repeats")
    data = Path(meta["cases"][0]["source"]).parents[len(Path(meta["cases"][0]["file"]).parts)]
    verify_files(meta, data)
    selected = []
    for index, case in enumerate(meta["cases"]):
        cpu = meta["cpus"][index % len(meta["cpus"])]
        records = list(pair_records(primary / "records", case, cpu))
        if all(validated(r) for r in records):
            selected.append((index, case, cpu))
    print(f"repeat PID {os.getpid()}, {len(selected)} jointly validated pairs", flush=True)
    for trial in (2, 3):
        output = primary / f"repeat-{trial}"
        output.mkdir(exist_ok=True)
        manifest = dict(trial=trial, primary_sha256=compare.digest(primary / "metadata.json"),
                        repeat_sha256=compare.digest(Path(__file__)), launcher_sha256=LAUNCHER,
                        timeout_s=meta["timeout_s"], memory_gib=meta["memory_gib"], cpus=meta["cpus"],
                        cases=[dict(**case, cpu=cpu, first_planner=PLANNERS[(i+trial-1) % 2])
                               for i, case, cpu in selected])
        provenance = output / "metadata.json"
        if provenance.exists():
            if read(provenance) != manifest:
                raise ValueError(f"Repeat metadata differs: {output}")
        elif any(output.iterdir()):
            raise ValueError(f"Existing repeat output has no provenance: {output}")
        else:
            compare.write_json(provenance, manifest)
        for subdirectory in ("records", "logs"):
            (output / subdirectory).mkdir(exist_ok=True)
        verify_files(meta, data)
        with ProcessPoolExecutor(max_workers=len(meta["cpus"])) as pool:
            jobs = [pool.submit(compare.lane, cpu, [(i+trial-1, c) for i, c, core in selected
                                                    if core == cpu], output, data,
                                meta["timeout_s"], meta["memory_gib"]) for cpu in meta["cpus"]]
            for job in jobs:
                job.result()
        verify_files(meta, data)
        counts = [all(validated(r) for r in list(pair_records(output / "records", c, core)))
                  for _, c, core in selected]
        print(f"repeat {trial}: {sum(counts)}/{len(counts)} pairs jointly validated", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("primary", type=Path)
    args = parser.parse_args()
    with (args.primary / "repeat.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args.primary.resolve())
