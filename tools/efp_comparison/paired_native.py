"""Three interleaved native GJP/stock EFP trials of each fast, cross-validated pair."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re

from compare import digest, write_json
from extended_native import native
import long_efp


def read(path):
    return json.loads(path.read_text())


def certified(record):
    return record["search"]["status"] == "solved" and all(
        record["replay"].get(p, {}).get("status") == "valid" for p in ("cpp", "efp"))


def run(args):
    out, data = args.output.resolve(), args.data.resolve()
    gjp = data / "gjp-coin-summary-3600s-16g"
    efp = data / "efp-3600s-16g"
    runtime = data / "efp-runtime/run-efp"
    binary = gjp / "jpm_cpp_solver"
    os.sched_setaffinity(0, {args.cpu})
    runtime_hash = digest(runtime.parent / "efp.out")
    if runtime_hash != read(efp / "metadata.json")["efp_build"]["executable_sha256"]:
        raise ValueError("Stock EFP binary changed")
    if digest(binary) != read(gjp / "metadata.json")["binary_sha256"]:
        raise ValueError("GJP binary changed")
    meta = dict(cpu=args.cpu, seconds=3600, gib=16, repeats=3, cutoff_s=args.cutoff,
                gjp_binary=digest(binary), efp_binary=runtime_hash, efp_wrapper=digest(runtime),
                harness_sha256=digest(Path(__file__)))
    if (out / "metadata.json").exists() and read(out / "metadata.json") != meta:
        raise ValueError("Repeat metadata changed")
    write_json(out / "metadata.json", meta)
    selected, excluded = {}, {}
    for source in sorted((gjp / "records").glob("*.json")):
        g = read(source)
        key = source.stem.removesuffix("dc")
        ep = efp / "records" / (key + ".json")
        if not ep.exists():
            excluded[key] = "awaiting EFP primary"
            continue
        e = read(ep)
        if g["sha256"] != e["sha256"] or digest(Path(g["source"])) != g["sha256"]:
            raise ValueError(key + ": source checksum mismatch")
        if not (certified(g) and certified(e)):
            excluded[key] = "primary status: GJP " + g["search"]["status"] + ", EFP " + e["search"]["status"]
        elif e["search"]["wall_s"] >= args.cutoff:
            excluded[key] = f"EFP primary wall {e['search']['wall_s']:.3f} s"
        else:
            selected[key] = (g, e)
    write_json(out / "cohort.json", dict(eligible=list(selected), excluded=excluded))
    items = list(selected.items())
    for rep in range(3):
        offset = len(items) * rep // 3
        for index, (key, (g,e)) in enumerate(items[offset:] + items[:offset]):
            target = out / "records" / f"{key}--r{rep+1}.json"
            if target.exists():
                continue
            method = e["method"]
            sequence = ["gjp", "efp"] if (index + rep + offset) % 2 == 0 else ["efp", "gjp"]
            result = dict(key=key, trial=rep+1, method=method, domain=g["domain"], file=g["file"],
                          suite=g["suite"], source_sha256=g["sha256"], order=sequence)
            for solver in sequence:
                logfile = out / "logs" / f"{key}--r{rep+1}--{solver}.log"
                if solver == "gjp":
                    record = native(binary, g, g["algorithm"], logfile, 3600, 16, coin_summary=True)
                    primary = g
                else:
                    record = long_efp.search(e, method, runtime, logfile, 3600, 16)
                    logs = logfile.read_text()
                    for label, name in [("Initial Built in ", "initial_s"), ("completed the search in ", "search_time")]:
                        timing = re.search(label + r"([\d.eE+\-]+)", logs)
                        if timing:
                            record[name] = float(timing[1])
                    primary = e
                if record["status"] != "solved" or record["plan"] != primary["search"]["plan"]:
                    raise ValueError(f"{key}/{solver}: timed plan differs from cross-validated primary")
                result[solver] = record
            write_json(target, result)
    print(f"{len(selected)} eligible, {len(excluded)} excluded, "
          f"{len(list((out/'records').glob('*.json')))} matched repeated pairs.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--data", type=Path, default=Path("../results"))
    parser.add_argument("--cpu", type=int, default=14)
    parser.add_argument("--cutoff", type=float, default=10.)
    args = parser.parse_args()
    for folder in ("records", "logs"):
        (args.output / folder).mkdir(parents=True, exist_ok=True)
    with (args.output / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run(args)
