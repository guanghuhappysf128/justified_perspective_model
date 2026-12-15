"""Retain default EFP agreement and adjudicate disagreements with explicit Kripke replay."""

import argparse
from collections import Counter
from contextlib import chdir
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from compare import DEFAULT_DATA, digest, write_json
from long_efp import run_limited


def evidence(check, run):
    if "archived_record" in check:
        return check["archived_record"]
    return str(run / "logs" / check["log"]) if "log" in check else None


def replay(kind, row, data, log, seconds, gib):
    actions = row["search"]["plan"]
    if kind == "deep":
        cmd = [data / "alternate-runtime/deep-build/bin/deep", row["source"], "-e", "-a", *actions, "-r"]
    else:
        cmd = [data / "efp-runtime/run-efp", row["source"], "-st", "KRIPKE_OPT", "-e", *actions]
    with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
        result, stdout = run_limited(cmd, log, seconds, gib)
    if "status" not in result:
        if kind == "deep":
            matched = re.search(r"Action executed:[ \t]*(.*?)\n\s*Plan length: (\d+)", stdout)
            valid = (bool(matched) and "Goal found :)" in stdout and int(matched[2]) == len(actions)
                     and [s.strip() for s in matched[1].split(",")] == actions)
        else:
            hits = re.findall(r"Goal found after the execution of (.*?)\s*:\)", stdout)
            valid = any([s.strip() for s in h.split(",")] == actions for h in hits) and "was not executable" not in stdout
        result["status"] = "valid" if valid else "invalid"
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--seconds", type=int, default=30)
    p.add_argument("--gib", type=int, default=1)
    p.add_argument("--cpu", type=int, default=1)
    a = p.parse_args()
    root, data = a.run.resolve(), a.data.resolve()
    os.sched_setaffinity(0, {a.cpu})
    cache = root / "adjudications"
    cache.mkdir(exist_ok=True)
    entries, counts = {}, {}
    for path in sorted((root / "records").glob("*.json")):
        row = json.loads(path.read_text())
        policy = row["planner"]
        if not policy.startswith("deep"):
            continue
        count = counts.setdefault(policy, Counter(attempted=0, returned=0, default_agreement=0,
                                                 independently_valid=0, kripke_only=0))
        count["attempted"] += 1
        search = row["search"]
        if search["status"] != "solved":
            continue
        count["returned"] += 1
        plan = search["plan"]
        checksum = hashlib.sha256(json.dumps(plan, separators=(",", ":")).encode()).hexdigest()
        key = f"{row['suite']}|{row['sha256']}|{policy}|{checksum}"
        raw = row["replay"]
        checks = {name: dict(status=v["status"], evidence=evidence(v, root))
                  for name, v in (("gjp", raw["cpp"]), ("efp_possibilities", raw["efp"]))}
        default_valid = all(v["status"] == "valid" for v in checks.values())
        count["default_agreement"] += int(default_valid)
        if not default_valid:
            if digest(Path(row["source"])) != row["sha256"]:
                raise RuntimeError(f"Input changed since search: {path}")
            for name in ("deep", "efp_kripke_opt"):
                log = cache / f"{path.stem}-{name}.log"
                rec = log.with_suffix(".json")
                old = json.loads(rec.read_text()) if rec.exists() else {}
                if old.get("key") != key or old.get("status") not in ("valid", "invalid"):
                    result = replay(name, row, data, log, a.seconds, a.gib)
                    write_json(rec, dict(key=key, seconds=a.seconds, gib=a.gib, **result))
                result = json.loads(rec.read_text())
                checks[name] = dict(status=result["status"], evidence=str(log), record=str(rec))
        kripke = checks.get("efp_kripke_opt", {}).get("status") == "valid"
        accepted = default_valid or (checks["gjp"]["status"] == "valid" and kripke)
        count["independently_valid"] += int(accepted)
        count["kripke_only"] += int(accepted and not default_valid)
        entries[key] = dict(suite=row["suite"], file=row["file"], sha256=row["sha256"], planner=policy,
                            plan_sha256=checksum, plan=plan, wall_s=search["wall_s"], source_record=str(path),
                            search_log=str(root / "logs" / search["log"]), default_agreement=default_valid,
                            independently_valid=accepted, checks=checks)
    result = dict(criteria="Native GJP plus original EFP POSSIBILITIES or KRIPKE_OPT accepts the exact full action sequence.",
                  efp_sha256=digest(data / "efp-runtime/efp.out"), deep_sha256=digest(data / "alternate-runtime/deep-build/bin/deep"),
                  counts=counts, entries=entries)
    write_json(root / "adjudication.json", result)
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
