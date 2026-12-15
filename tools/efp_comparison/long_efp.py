"""Stock EFP searches on the original 32 group comparison inputs with per-process limits."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import signal
import subprocess
import threading
import time

from compare import cases, DEFAULT_DATA, ENV, write_json


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_limited(command, log, seconds, gib):
    args = ["prlimit", f"--as={gib * 1024**3}", "--core=0", "--", *map(str, command)]
    fired = []
    finished = threading.Event()
    with log.open("wb") as output:
        start = time.monotonic()
        process = subprocess.Popen(args, start_new_session=True, stdout=output,
                                   stderr=subprocess.STDOUT, env=ENV)
        def guard():
            while not finished.wait(min(2, max(0, seconds - (time.monotonic() - start)))):
                if time.monotonic() - start >= seconds:
                    reason = "deadline"
                else:
                    # The pinned runtime can remain stuck in abort after printing
                    # its fatal allocation error. Record both facts in the result.
                    with log.open("rb") as stream:
                        stream.seek(max(0, log.stat().st_size - 2048))
                        tail = stream.read()
                    if not (b"terminate called after throwing" in tail and b"std::bad_alloc" in tail):
                        continue
                    reason = "fatal_allocation_message"
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                    fired.append(reason)
                except ProcessLookupError:
                    pass
                return
        watchdog = threading.Thread(target=guard, daemon=True)
        watchdog.start()
        try:
            _, code, usage = os.wait4(process.pid, 0)
            elapsed = time.monotonic() - start
            process.returncode = os.waitstatus_to_exitcode(code)
        finally:
            finished.set()
            watchdog.join()
    text = log.read_text(errors="replace")
    record = dict(command=args, log=log.name, exit_code=process.returncode, wall_s=elapsed,
                  user_s=usage.ru_utime, system_s=usage.ru_stime, max_rss_kib=usage.ru_maxrss,
                  watchdog=fired[0] if fired else None)
    if "std::bad_alloc" in text or "Cannot allocate memory" in text:
        record["status"] = "memory"
    elif record["watchdog"] == "deadline":
        record["status"] = "timeout"
    elif process.returncode:
        record["status"] = "error"
    return record, text


def search(case, method, runtime, log, sec, gib, bisimulation=None, representation=None):
    options = ["-search_type", "BFS"] if method == "bfs" else ["-h", "SUBGOALS"]
    if bisimulation:
        options.extend(["-bis", bisimulation])
    if representation:
        options.extend(["-st", representation])
    rec, text = run_limited([runtime, case["source"], *options, "-check_visited"], log, sec, gib)
    if "status" not in rec:
        solution = re.search(r"Plan Length: (\d+)\s+Executed actions:[ \t]*([^\n]*)", text)
        expanded = re.search(r"Expanded Nodes: (\d+)", text)
        if solution and expanded and "Well Done, Goal found in" in text:
            actions = [a.strip() for a in solution[2].split(",") if a.strip()]
            if len(actions) == int(solution[1]):
                rec.update(status="solved", plan=actions, expanded=int(expanded[1]))
        if "status" not in rec:
            rec["status"] = ("exhausted" if any(s in text for s in
                ["No plan found for this goal.", "It does not exists any Plan"]) else "error")
    return rec


def validate(case, method, plan, runtime, solver, log, sec, gib, representation=None):
    if method == "cpp":
        rec, text = run_limited([solver, "--efp", case["source"], "--timeout", sec,
            "--memory-mib", gib * 1024, "--replay", *plan], log, sec, gib)
        if "status" not in rec:
            result = json.loads(text)
            rec["status"] = {"SUCC": "valid", "INVALID": "invalid", "TIMEOUT": "timeout",
                             "MEMORYOUT": "memory"}.get(result["running"], "error")
            rec["goal_results"] = result.get("goal_results", [])
        return rec
    state = ["-st", representation] if representation else []
    rec, text = run_limited([runtime, case["source"], *state, "-e", *plan], log, sec, gib)
    declarations = re.sub(r"%[^\n]*", "", Path(case["source"]).read_text())
    allowed = {a.strip() for group in re.findall(r"(?:^|;)\s*action\s+([^;]+)", declarations)
               for a in group.split(",")}
    if rec.get("status") in (None,"error") and (not set(plan) <= allowed or "was not executable" in text):
        rec["status"] = "invalid"
        return rec
    if "status" not in rec:
        msgs = re.findall(r"Goal found after the execution of (.*?)\s*:\)", text)
        matched = any([s.strip() for s in msg.split(",")] == plan for msg in msgs)
        rec["status"] = "valid" if plan and set(plan) <= allowed and matched and "was not executable" not in text else "invalid"
    return rec


def ordered(tasks):
    work = [(c, method) for c in tasks for method in ("bfs", "greedy")]
    def priority(entry):
        c, method = entry
        if c["file"].endswith("/Coin_in_the_Box__pl_10.txt") and method == "bfs":
            return (0, c["file"], method)
        hard = (c["file"].startswith("CC/CC_2_4_4/") or
                (c["file"].startswith("CoinBox_Rich/") and not re.search(r"pl_[67]\.txt$", c["file"])))
        return (2 if hard else 1, c["file"], method)
    return sorted(work, key=priority)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--gib", type=int, default=16)
    options = parser.parse_args()
    os.sched_setaffinity(0, {options.cpu})
    data, out = options.data.resolve(), options.output.resolve()
    runtime = data / "efp-runtime/run-efp"
    binary = runtime.parent / "efp.out"
    build = json.loads((runtime.parent / "build-info.json").read_text())
    if digest(binary) != build["executable_sha256"]:
        raise ValueError("archived EFP binary checksum differs")
    solver = data / "efp-native-cpp-60s/jpm_cpp_solver"
    tasks = cases(data)
    for directory in ("records", "logs", "locks"):
        (out / directory).mkdir(parents=True, exist_ok=True)
    manifest = dict(seconds=options.seconds, gib=options.gib, platform=platform.platform(),
                    efp_build=build, efp_wrapper_sha256=digest(runtime), validator_cpp_sha256=digest(solver),
                    harness_sha256=digest(Path(__file__)), cases=tasks,
                    resource_limits="RLIMIT_AS for search and replay, RLIMIT_CORE=0; fresh process per command",
                    policies={"bfs":"-search_type BFS -check_visited","greedy":"-h SUBGOALS -check_visited"})
    with (out / "locks/metadata").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        meta_path = out / "metadata.json"
        if meta_path.exists() and json.loads(meta_path.read_text()) != manifest:
            raise ValueError("incompatible existing manifest")
        write_json(meta_path, manifest)
    for case, method in ordered(tasks):
        key = f"{case['suite']}--{case['file'][:-4].replace('/', '--')}--{method}"
        path = out / "records" / (key + ".json")
        with (out / "locks" / key).open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            if path.exists():
                continue
            print("START", key, "CPU", options.cpu, flush=True)
            def log(stage):
                return out / "logs" / (key + "." + stage + ".log")
            args = (options.seconds, options.gib)
            rec = search(case, method, runtime, log("search"), *args)
            replay = {}
            if rec["status"] == "solved":
                for checker in ("cpp", "efp"):
                    replay[checker] = validate(case,checker,rec["plan"],runtime,solver,log("replay-"+checker),*args)
            write_json(path, dict(**case, search=rec, replay=replay, method=method, planner="efp", cpu=options.cpu))
            print("DONE", key, rec["status"], f"{rec['wall_s']:.3f}",
                  [r["status"] for r in replay.values()], flush=True)


if __name__ == "__main__":
    main()
