"""Run both native GJP searches in fixed CPU lanes. Restart with the same arguments to resume."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import fcntl
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import threading
import time

from compare import cases, digest, ENV, run, write_json


def native(binary, case, algorithm, log, seconds, gib, plan=None, coin_summary=False, coin_history=False):
    cmd = ["prlimit", f"--as={gib*1024**3}", f"--cpu={seconds+3}", "--", str(binary),
           "--efp", case["source"], "--search", algorithm, "--timeout", str(seconds),
           "--memory-mib", str(gib*1024)]
    if coin_summary:
        cmd.append("--coin-summary")
    if coin_history:
        cmd.append("--coin-history")
    if plan is not None:
        cmd.extend(["--replay", *plan])
    with log.open("wb") as out:
        start = time.monotonic()
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, env=ENV,
                                start_new_session=True)
        def stop():
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        timer = threading.Timer(max(0., seconds-(time.monotonic()-start)), stop)
        timer.start()
        try:
            _, status, usage = os.wait4(proc.pid, 0)
            elapsed = time.monotonic()-start
            proc.returncode = os.waitstatus_to_exitcode(status)
        finally:
            timer.cancel()
            timer.join()
    text = log.read_text(errors="replace").strip()
    result = dict(command=cmd, wall_s=elapsed, peak_rss_kib=usage.ru_maxrss,
                  user_s=usage.ru_utime, system_s=usage.ru_stime,
                  exit_code=proc.returncode, log=log.name)
    if proc.returncode == -signal.SIGKILL and elapsed >= seconds:
        result["status"] = "timeout"
    elif proc.returncode == 0:
        payload = json.loads(text)
        result.update(payload)
        result["status"] = {"SUCC": "solved" if plan is None else "valid", "INVALID": "invalid",
                            "UNSOLVED": "exhausted", "MEMORYOUT": "memory",
                            "TIMEOUT": "timeout"}[payload["running"]]
    else:
        result["status"] = "memory" if "bad_alloc" in text or "Cannot allocate memory" in text else "error"
    return result


def archived_validations(data):
    found = {}
    for name in ("efp-native-cpp-60s", "efp-native-cpp-greedy-60s", "efp-wall-60s"):
        base = data / name
        for path in sorted((base / "records").glob("*.json")):
            record = json.loads(path.read_text())
            check = record.get("replay", {}).get("efp", {})
            plan = record.get("search", {}).get("plan")
            if plan and check.get("status") == "valid":
                found[record["sha256"], tuple(plan)] = path
        for path in sorted((base / "extended-replays").glob("*.json")):
            record = json.loads(path.read_text())
            if record["native_replay"]["status"] == "valid":
                found[record["source_sha256"], tuple(record["plan"])] = path
    return found


def lane(cpu, jobs, out, limits, background, known, coin_summary, reference, coin_history=False,
         progress_path=None):
    os.sched_setaffinity(0, {cpu})
    seconds, gib = limits
    data, binary = background, out / "jpm_cpp_solver"
    progress = progress_path or out / f"lane-{cpu}.json"
    reference_has_history_flag = reference and "--coin-history" in subprocess.check_output(
        [str(reference), "--help"], text=True)
    for case, kind in jobs:
        key = case["suite"] + "--" + case["file"][:-4].replace("/", "--") + "--" + kind
        target = out / "records" / f"{key}.json"
        if target.exists():
            continue
        if digest(Path(case["source"])) != case["sha256"]:
            raise ValueError(f"Input changed: {case['source']}")
        state = dict(cpu=cpu, key=key, stage="search", started=time.time())
        write_json(progress, state)
        print("START", cpu, key, flush=True)
        search_file = out / "search" / f"{key}.json"
        if search_file.exists():
            search = json.loads(search_file.read_text())
        else:
            search = native(binary, case, kind, out / "logs" / f"{key}.search.log", seconds, gib,
                            coin_summary=coin_summary, coin_history=coin_history)
            write_json(search_file, search)
        replay = {}
        if search["status"] == "solved":
            plan = search["plan"]
            write_json(progress, dict(state, stage="validation"))
            replay["cpp"] = native(binary, case, kind, out / "logs" / f"{key}.replay-cpp.log",
                                   seconds, gib, plan, coin_summary=coin_summary, coin_history=coin_history)
            if reference:
                replay["history"] = native(reference, case, kind, out / "logs" / f"{key}.replay-history.log",
                                           seconds, gib, plan, coin_history=reference_has_history_flag)
            prior = known.get((case["sha256"], tuple(plan)))
            if prior is None:
                replay["efp"] = run("efp", case, data / "efp-runtime", out / "logs" / f"{key}.replay-efp.log",
                                    seconds, gib, plan)
            else:
                replay["efp"] = dict(status="valid", exact_plan_evidence=str(prior), sha256=digest(prior))
        write_json(target, dict(**case, cpu=cpu, algorithm=kind, search=search, replay=replay))
        print("FINISH", cpu, key, search["status"], round(search["wall_s"], 3),
              search.get("peak_rss_kib"), [r["status"] for r in replay.values()], flush=True)
    write_json(progress, dict(cpu=cpu, stage="complete", at=time.time()))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("output", type=Path)
    p.add_argument("--binary", type=Path, default=Path("cpp/build/jpm_cpp_solver"))
    p.add_argument("--data", type=Path, default=Path("../results"))
    p.add_argument("--cpus", default="2,4")
    p.add_argument("--seconds", type=int, default=3600)
    p.add_argument("--gib", type=int, default=16)
    p.add_argument("--manifest", type=Path, help="Alternative list of cases (same fields as cases())")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--coin-summary", action="store_true")
    mode.add_argument("--coin-history", action="store_true", help="Force the historical Coin search on current builds")
    p.add_argument("--reference-binary", type=Path, help="Also replay plans with this frozen GJP history solver")
    args = p.parse_args()
    out, data = args.output.resolve(), args.data.resolve()
    cpus = list(map(int, args.cpus.split(",")))
    if not cpus or len(cpus) != len(set(cpus)) or not set(cpus) <= os.sched_getaffinity(0):
        p.error("supply distinct available CPUs")
    tasks = json.loads(args.manifest.read_text()) if args.manifest else cases(data)
    for folder in ["logs", "records", "search"]:
        (out / folder).mkdir(parents=True, exist_ok=True)
    lock = (out / "run.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    config = dict(seconds=args.seconds, gib=args.gib, cpus=cpus, platform=platform.platform(), reps=1,
                  cpu_model=next(s.split(":",1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                                 if s.startswith("model name")),
                  binary_sha256=digest(args.binary), cases=tasks)
    if args.coin_summary:
        config["coin_summary"] = True
    if args.coin_history:
        config["coin_history"] = True
    reference = args.reference_binary.resolve() if args.reference_binary else None
    if reference:
        config["reference_binary_sha256"] = digest(reference)
    meta = out / "metadata.json"
    if meta.exists() and json.loads(meta.read_text()) != config:
        p.error("existing output directory has different run settings")
    write_json(meta, config)
    binary = out / "jpm_cpp_solver"
    if not binary.exists():
        shutil.copy2(args.binary, binary)
    if digest(binary) != config["binary_sha256"]:
        p.error("frozen executable differs")
    known = archived_validations(data)
    # Start with previously unresolved Rich trials and then cover the quick cohort.
    # Both algorithms run on the same logical CPU for any particular input.
    ordered = sorted(tasks, key=lambda c: (0 if "pl_18.txt" in c["file"] else
                                            1 if "pl_21.txt" in c["file"] else
                                            2 if "CoinBox_Rich" not in c["file"] else 3, c["source"]))
    with ProcessPoolExecutor(max_workers=len(cpus)) as pool:
        futures = []
        for index, cpu in enumerate(cpus):
            jobs = []
            for j, case in enumerate(ordered[index::len(cpus)]):
                modes = ("bfsdc", "greedy") if (index+j)%2 == 0 else ("greedy", "bfsdc")
                jobs.extend((case, k) for k in modes)
            futures.append(pool.submit(lane, cpu, jobs, out, (args.seconds, args.gib), data, known,
                                       args.coin_summary, reference, args.coin_history))
        for future in futures:
            future.result()
    write_json(out / "complete.json", dict(records=len(list((out / "records").glob("*.json"))), at=time.time()))


if __name__ == "__main__":
    main()
