"""Fresh-process, paired wall-clock benchmark for the published EFP group tasks (Linux)."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import sys
import threading
import time


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_DATA = ROOT.parent / "results"
ENV = dict(os.environ, LC_ALL="C", PYTHONHASHSEED="0", OPENBLAS_NUM_THREADS="1",
           OMP_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases(data):
    found = []
    for suite, directory in (("ICAPS20", "efp-source"), ("deep", "efp-deep-source")):
        for source in sorted((data / directory).rglob("*.txt")):
            rel = source.relative_to(data / directory)
            family = rel.parts[0]
            domain = {"CC": "cc", "Coin_In_The_Box": "coin", "CoinBox_Rich": "coin",
                      "Assemble": "assembly"}.get(family)
            content = re.sub(r"%[^\n]*", "", source.read_text())
            goals = [s.strip() for s in content.split(";") if s.strip().startswith("goal ")]
            if domain and (any(re.search(r"\bC\s*\(", goal) for goal in goals)
                           or rel.as_posix() == "Assemble/Assemble_C/Assemble_C__pl_5.txt"):
                found.append(dict(suite=suite, domain=domain, file=str(rel), source=str(source),
                                  sha256=digest(source), goals=goals))
    if [sum(c["suite"] == suite for c in found) for suite in ("ICAPS20", "deep")] != [21, 11]:
        raise ValueError("Expected 21 original ICAPS20 tasks and 11 distinct additions from deep")
    return found


def write_json(path, record):
    temporary = path.with_suffix(".partial")
    temporary.write_text(json.dumps(record, indent=2) + "\n")
    temporary.replace(path)


def run_process(command, log, seconds, gib):
    # Use a blocking wait and a watchdog so fast solves are timed at process exit.
    # The native EFP wrapper uses a PID namespace with --die-with-parent.
    command = ["prlimit", f"--as={gib * 1024**3}", "--", *map(str, command)]
    with log.open("wb") as stream:
        start = time.perf_counter()
        process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                   env=ENV, start_new_session=True)
        def expire():
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        timer = threading.Timer(max(0, seconds - (time.perf_counter() - start)), expire)
        timer.start()
        code = process.wait()
        elapsed = time.perf_counter() - start
        timer.cancel()
        timer.join()
    text = log.read_text(errors="replace")
    record = dict(wall_s=elapsed, exit_code=code, command=command, log=log.name)
    if code == -signal.SIGKILL and elapsed >= seconds:
        record["status"] = "timeout"
    elif "std::bad_alloc" in text or "MemoryError" in text or "Cannot allocate memory" in text:
        record["status"] = "memory"
    elif code != 0:
        record["status"] = "error"
    return record, text


def run(planner, case, runtime, log, seconds, gib, plan=None):
    source = Path(case["source"])
    if planner == "gjp":
        cmd = [sys.executable, HERE / "worker.py", case["domain"], source, seconds, gib]
        if plan is not None:
            cmd += ["--replay", *plan]
    else:
        cmd = [runtime / "run-efp", source]
        cmd += ["-search_type", "BFS", "-check_visited"] if plan is None else ["-e", *plan]
    record, output = run_process(cmd, log, seconds, gib)
    if "status" in record:
        return record
    if planner == "gjp":
        result = json.loads(output.strip().splitlines()[-1])
        statuses = {"SUCC": "solved" if plan is None else "valid", "UNSOLVED": "exhausted",
                    "INVALID": "invalid", "MEMORYOUT": "memory", "TIMEOUT": "timeout"}
        record["status"] = statuses[result["running"]]
        record["expanded"] = result["expanded"]
        if record["status"] == "solved":
            record["plan"] = result["plan"]
        if "reason" in result:
            record["reason"] = result["reason"]
    elif plan is not None:
        messages = re.findall(r"Goal found after the execution of (.*?)\s*:\)", output)
        recognized = set()
        declarations = re.sub(r"%[^\n]*", "", source.read_text())
        for group in re.findall(r"(?:^|;)\s*action\s+([^;]+)", declarations):
            recognized.update(x.strip() for x in group.split(","))
        valid = (bool(plan) and set(plan) <= recognized and
                 any([a.strip() for a in line.split(",")] == plan for line in messages)
                 and "was not executable" not in output)
        # All selected instances have a non-initial goal. Flag an unexpected
        # empty solution for investigation rather than accepting an empty -e run.
        record["status"] = "valid" if valid else "invalid"
    elif "Well Done, Goal found in" in output:
        match = re.search(r"Plan Length: (\d+)\s+Executed actions:[ \t]*([^\n]*)", output)
        actions = [s.strip() for s in match[2].split(",") if s.strip()] if match else []
        if match and len(actions) == int(match[1]):
            record.update(status="solved", plan=actions,
                          expanded=int(re.search(r"Expanded Nodes: (\d+)", output)[1]))
        else:
            record["status"] = "error"
    else:
        record["status"] = "exhausted" if "No plan found for this goal." in output else "error"
    return record


def lane(cpu, indexed_cases, output, data, seconds, gib):
    os.sched_setaffinity(0, {cpu})
    for index, case in indexed_cases:
        planners = ("efp", "gjp") if index % 2 == 0 else ("gjp", "efp")
        for planner in planners:
            key = f"{case['suite']}--{case['file'].replace('/', '--')[:-4]}--{planner}"
            target = output / "records" / f"{key}.json"
            if target.exists():
                continue
            def invoke(engine, suffix, plan=None):
                return run(engine, case, data / "efp-runtime", output / "logs" / f"{key}.{suffix}.log",
                           seconds, gib, plan)
            search = invoke(planner, "search")
            replay = {}
            if search["status"] == "solved":
                for validator in ("efp", "gjp"):
                    replay[validator] = invoke(validator, f"replay-{validator}", search["plan"])
            record = dict(**case, cpu=cpu, planner=planner, search=search, replay=replay)
            write_json(target, record)
            print(f"{key} {search['status']} {search['wall_s']:.3f}s "
                  f"{[v['status'] for v in replay.values()]}", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--seconds", type=int, default=60)
    p.add_argument("--gib", type=int, default=8)
    p.add_argument("--cpus", default=str(min(os.sched_getaffinity(0))))
    opts = p.parse_args()
    data, output = opts.data.resolve(), opts.output.resolve()
    cpus = list(map(int, opts.cpus.split(",")))
    if (len(set(cpus)) != len(cpus) or not set(cpus) <= os.sched_getaffinity(0)
            or min(opts.seconds, opts.gib) <= 0):
        p.error("Supply distinct available CPUs and positive resource limits")
    tasks = cases(data)
    for name in ("records", "logs"):
        (output / name).mkdir(parents=True, exist_ok=True)
    sources = sorted([*(ROOT / "jp").rglob("*.py"), *HERE.glob("*.py")])
    meta = dict(timeout_s=opts.seconds, memory_gib=opts.gib, cpus=cpus, reps=1,
                platform=platform.platform(), python=sys.version,
                cpu_model=next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                               if s.startswith("model name")),
                efp_build=json.loads((data / "efp-runtime/build-info.json").read_text()),
                git_base=subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip(),
                implementation_sha256={str(f.relative_to(ROOT)): digest(f) for f in sources},
                cases=tasks)
    metadata = output / "metadata.json"
    if metadata.exists() and json.loads(metadata.read_text()) != meta:
        p.error("Existing run metadata differs; use a fresh output directory")
    write_json(metadata, meta)
    with ProcessPoolExecutor(max_workers=len(cpus)) as pool:
        jobs = [pool.submit(lane, cpu, list(enumerate(tasks))[i::len(cpus)], output, data,
                            opts.seconds, opts.gib) for i, cpu in enumerate(cpus)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
