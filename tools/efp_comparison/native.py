"""Run native GJP on the original inputs, pairing by checksum with the archived BFS runs."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import json
import os
from pathlib import Path
import platform
import shutil
from statistics import median

from compare import DEFAULT_DATA, cases, digest, run, run_process, write_json


def native(binary, case, kind, log, seconds, gib, plan=None):
    command = [binary, "--efp", case["source"], "--search", kind, "--timeout", seconds,
               "--memory-mib", gib * 1024]
    if plan is not None:
        command.extend(["--replay", *plan])
    info, text = run_process(command, log, seconds, gib)
    if "status" not in info:
        result = json.loads(text)
        states = {"SUCC": "solved" if plan is None else "valid", "UNSOLVED": "exhausted",
                  "MEMORYOUT": "memory", "TIMEOUT": "timeout", "INVALID": "invalid"}
        info.update(result, status=states[result["running"]])
    return info


def lane(cpu, tasks, baseline, out, data, kind):
    os.sched_setaffinity(0, {cpu})
    opts = json.loads((baseline / "metadata.json").read_text())
    sec, gib = opts["timeout_s"], opts["memory_gib"]
    binary = out / "jpm_cpp_solver"
    for case in tasks:
        key = case["suite"] + "--" + case["file"][:-4].replace("/", "--")
        target = out / "records" / (key + ".json")
        if target.exists():
            continue
        old = {}
        for planner in ("efp", "gjp"):
            record = json.loads((baseline / "records" / f"{key}--{planner}.json").read_text())
            if record["sha256"] != case["sha256"] or record["cpu"] != cpu:
                raise ValueError(f"Unmatched input or CPU for {key}")
            old[planner] = record["search"]
        def log(stage):
            return out / "logs" / f"{key}.{stage}.log"
        search = native(binary, case, kind, log("search"), sec, gib)
        replay = {}
        if search["status"] == "solved":
            plan = search["plan"]
            replay["cpp"] = native(binary, case, kind, log("replay-cpp"), sec, gib, plan)
            extended = baseline / "extended-replays" / f"{key}--gjp--replay-efp.json"
            prior = json.loads(extended.read_text()) if extended.exists() else {}
            if (prior.get("source_sha256") == case["sha256"] and prior.get("plan") == plan
                    and prior["native_replay"]["status"] == "valid"):
                replay["efp"] = dict(prior["native_replay"], reused=str(extended),
                                     limits=[prior["seconds"], prior["memory_gib"]])
            else:
                replay["efp"] = run("efp", case, data / "efp-runtime", log("replay-efp"), sec, gib, plan)
        write_json(target, dict(**case, cpu=cpu, search=search, replay=replay, baseline=old))
        print(key, search["status"], round(search["wall_s"], 3),
              [v["status"] for v in replay.values()], flush=True)


def report(out, kind):
    rows = [json.loads(p.read_text()) for p in sorted((out / "records").glob("*.json"))]
    extended = {}
    for path in sorted((out / "extended-replays").glob("*.json")):
        entry = json.loads(path.read_text())
        parent = out / "records" / entry["parent_record"]
        record = json.loads(parent.read_text())
        if (entry["parent_record_sha256"] != digest(parent) or entry["source_sha256"] != record["sha256"]
                or entry["plan"] != record["search"].get("plan")):
            raise ValueError(f"Extended replay does not match primary record: {path}")
        extended[record["suite"], record["file"]] = entry["native_replay"]["status"]
    groups = sorted({(r["suite"], r["domain"]) for r in rows})
    lines = [f"# Native GJP {kind} on the EFP comparison inputs", "",
             "Native search times are fresh-process wall seconds including parsing and startup. "
             "Each input was run once on its original logical CPU with 60 seconds and 8 GiB. "
             "EFP and Python columns use the archived BFS runs on the same sources and CPUs. "
             "Medians use instances solved by all three planners and whose new native plan passed both replays.", "",
             "| Suite / domain | Inputs | C++ solved | Validated | Python solved | EFP solved | Shared | C++ s | Python s | EFP s |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    def valid(r):
        native_ok = r["replay"].get("cpp", {}).get("status") == "valid"
        efp_status = r["replay"].get("efp", {}).get("status")
        return native_ok and (efp_status == "valid" or extended.get((r["suite"], r["file"])) == "valid")
    for suite, domain in [*groups, ("All", "all")]:
        subset = [r for r in rows if suite == "All" or (suite, domain) == (r["suite"], r["domain"])]
        shared = [r for r in subset if valid(r) and
                  all(b["status"] == "solved" for b in r["baseline"].values())]
        n = [len(subset), sum(r["search"]["status"] == "solved" for r in subset),
             sum(map(valid, subset)), *[sum(r["baseline"][p]["status"] == "solved" for r in subset)
                                        for p in ("gjp", "efp")], len(shared)]
        samples = [[r["search"]["wall_s"] for r in shared]] + [
            [r["baseline"][p]["wall_s"] for r in shared] for p in ("gjp", "efp")]
        times = [f"{median(s):.5g}" if s else "—" for s in samples]
        lines.append("| " + " | ".join([f"{suite} / {domain}", *map(str, n), *times]) + " |")
    lines += ["", "Validation includes EFP replays of the two larger CC instances at 300 seconds and 16 GiB. "
              "An existing validation is reused only for the identical source checksum and exact plan. "
              "The JSON records identify reused and fresh extended replays. Search coverage and wall times "
              "always use the original limits.", "",
              "| Instance | C++ outcome | Wall s | Expanded | Pruned | Steps | C++ / EFP replay |",
              "|---|---|---:|---:|---:|---:|---|"]
    for r in rows:
        s = r["search"]
        replay = " / ".join(v["status"] for v in r["replay"].values()) or "—"
        if (r["suite"], r["file"]) in extended:
            replay += " (extended EFP: " + extended[r["suite"], r["file"]] + ")"
        elif "reused" in r["replay"].get("efp", {}):
            replay += " (archived extended EFP)"
        vals = [r["suite"] + "/" + r["file"], s["status"], f'{s["wall_s"]:.5g}',
                s.get("expanded", "—"), s.get("pruned_by_visited", "—"),
                len(s["plan"]) if s["status"] == "solved" else "—",
                replay]
        lines.append("| " + " | ".join(map(str, vals)) + " |")
    (out / "report.md").write_text("\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--search", choices=["bfsdc", "greedy"], default="bfsdc")
    args = parser.parse_args()
    data, out = args.data.resolve(), args.output.resolve()
    baseline = data / "efp-wall-60s"
    opts = json.loads((baseline / "metadata.json").read_text())
    tasks = cases(data)
    cpus = opts["cpus"]
    if not set(cpus) <= os.sched_getaffinity(0):
        parser.error("archived CPUs unavailable")
    for d in ("logs", "records"):
        (out / d).mkdir(parents=True, exist_ok=True)
    metadata = dict(binary_sha256=digest(args.binary), baseline_metadata_sha256=digest(baseline / "metadata.json"),
                    cases=[c["sha256"] for c in tasks], cpus=cpus, search=args.search, platform=platform.platform(),
                    timeout_s=opts["timeout_s"], memory_gib=opts["memory_gib"], repetitions=1)
    meta = out / "metadata.json"
    if meta.exists() and json.loads(meta.read_text()) != metadata:
        parser.error("different inputs or executable in existing output directory")
    write_json(meta, metadata)
    if args.binary.resolve() != out / "jpm_cpp_solver":
        shutil.copy2(args.binary, out / "jpm_cpp_solver")
    with ProcessPoolExecutor(max_workers=len(cpus)) as pool:
        jobs = [pool.submit(lane, cpu, tasks[i::len(cpus)], baseline, out, data, args.search)
                for i, cpu in enumerate(cpus)]
        for job in jobs:
            job.result()
    report(out, args.search)


if __name__ == "__main__":
    main()
