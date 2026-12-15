"""Compare GJP and EFP on the eight supplementary ICAPS20 fixtures."""

import argparse
import json
import os
from pathlib import Path
import re

from compare import DEFAULT_DATA, digest, write_json
from long_efp import run_limited, search, validate


def replay_pair(case, plan, runtime, binary, output, seconds, gib):
    return {
        checker: validate(case, checker, plan, runtime, binary, Path(f"{output}.{checker}.log"), seconds, gib)
        for checker in ("efp", "cpp")
    }


def run_policy(case, method, runtime, binary, dest, seconds, gib):
    prefix = dest / (Path(case["file"]).stem + "--" + method)
    efp = search(case, method, runtime, Path(f"{prefix}.efp.log"), seconds, gib)
    result = {"efp": efp}
    truncated = None
    if efp["status"] == "solved":
        result["efp_replays"] = replay_pair(case, efp["plan"], runtime, binary, f"{prefix}.efp", seconds, gib)
        if method == "bfs" and len(efp["plan"]) > 1:
            truncated = replay_pair(case, efp["plan"][:-1], runtime, binary, f"{prefix}.truncated", seconds, gib)
    native, log = run_limited([
        binary, "--efp", case["source"], "--search", "bfsdc" if method == "bfs" else "greedy",
        "--timeout", seconds, "--memory-mib", 1024 * gib,
    ], Path(f"{prefix}.cpp.log"), seconds, gib)
    if log.lstrip().startswith("{"):
        native.update(json.loads(log))
    result["cpp"] = native
    if native.get("running") == "SUCC":
        result["cpp_replays"] = replay_pair(case, native["plan"], runtime, binary, f"{prefix}.cpp", seconds, gib)
    return result, truncated


def observer_controls(upstream, runtime, binary, dest, seconds, gib):
    controls = []
    for name, expected in (("CB_simple__pl_6.txt", "valid"), ("CB_oblivious__pl_6.txt", "invalid")):
        original = upstream / "CB_simple" / name
        contents = re.sub(r"%[^\n]*", "", original.read_text())
        adapted = dest / ("control-" + name)
        adapted.write_text(re.sub(r"\bgoal\s+[^;]+;", "", contents) + "\ngoal B(b,tails);\n")
        plan = ["peek_up_key_a", "open_a", "peek_a"]
        replays = replay_pair({"source": str(adapted)}, plan, runtime, binary, dest/adapted.stem, seconds, gib)
        controls.append(dict(original=name, original_sha256=digest(original), adapted_goal="B(b,tails)",
                             expected=expected, plan=plan, replays=replays))
    return controls


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--gib", type=int, default=16)
    args = parser.parse_args()
    if args.seconds < 1 or args.gib < 1:
        parser.error("time and memory limits must be positive")
    os.sched_setaffinity(0, {args.cpu})
    binary, dest = args.binary.resolve(), args.output.resolve()
    runtime = args.data.resolve() / "efp-runtime/run-efp"
    upstream = runtime.parent / "upstream/exp/pre_IJCAI2021/ICAPS20"
    cases = sorted((upstream/"CB_simple").glob("*.txt")) + sorted((upstream/"correctness/newma_example").glob("*.txt"))
    if len(cases) != 8:
        raise ValueError(f"Expected eight upstream fixtures in {upstream}, found {len(cases)}")
    (dest/"records").mkdir(parents=True, exist_ok=True)
    manifest = dict(cpu=args.cpu, diagnostic_seconds=args.seconds, diagnostic_gib=args.gib,
                    efp_sha256=digest(runtime.parent/"efp.out"), gjp_sha256=digest(binary),
                    wrapper_sha256=digest(runtime), fixtures={str(p.relative_to(upstream)): digest(p) for p in cases})
    previous = dest/"metadata.json"
    if previous.exists() and json.loads(previous.read_text()) != manifest:
        raise ValueError(f"Existing fixture measurements in {dest} use different inputs, binaries or limits")
    if not previous.exists() and any((dest/"records").glob("*.json")):
        raise ValueError(f"Existing checkpoints in {dest} have no matching manifest")
    write_json(previous, manifest)
    records = []
    failures = []
    for path in cases:
        name = str(path.relative_to(upstream))
        case = dict(source=str(path), file=name, sha256=manifest["fixtures"][name])
        text = re.sub(r"%[^\n]*", "", path.read_text())
        record = dict(**case, goals=[s.strip() for s in text.split(";") if s.strip().startswith("goal ")])
        for method in ("bfs", "greedy"):
            checkpoint = dest/"records"/f"{path.stem}--{method}.json"
            if checkpoint.exists():
                saved = json.loads(checkpoint.read_text())
                if saved["sha256"] != case["sha256"] or saved["cpu"] != args.cpu:
                    raise ValueError(f"Incompatible fixture checkpoint {checkpoint}")
            else:
                result, truncated = run_policy(case, method, runtime, binary, dest, args.seconds, args.gib)
                saved = dict(**case, cpu=args.cpu, result=result, truncated_bfs_replays=truncated)
                write_json(checkpoint, saved)
            result = saved["result"]
            record[method] = result
            for key in ("efp_replays","cpp_replays"):
                if key in result and any(r["status"] != "valid" for r in result[key].values()):
                    failures.append((name,method,key))
            if saved["truncated_bfs_replays"] is not None:
                record["truncated_bfs_replays"] = saved["truncated_bfs_replays"]
                if any(r["status"] != "invalid" for r in record["truncated_bfs_replays"].values()):
                    failures.append((name,method,"truncated_bfs_replays"))
        records.append(record)
        print(name, [(record[m]["efp"]["status"], record[m]["cpp"].get("running")) for m in ("bfs","greedy")], flush=True)
    write_json(dest/"results.json", dict(**manifest, records=records))
    controls = observer_controls(upstream, runtime, binary, dest, args.seconds, args.gib)
    write_json(dest/"observer-controls.json", controls)
    for control in controls:
        if any(r["status"] != control["expected"] for r in control["replays"].values()):
            failures.append((control["original"], "observer control"))
    if failures:
        raise ValueError(f"Replay mismatch: {failures}")


if __name__ == "__main__":
    main()
