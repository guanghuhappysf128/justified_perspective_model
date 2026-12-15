"""Time Deep or PLATO on original EFP inputs, then cross-check returned plans."""
import argparse
import fcntl
import json
import os
import platform
import re
import subprocess
from pathlib import Path
from statistics import median

from compare import DEFAULT_DATA, HERE, cases, digest, write_json
from extended_native import archived_validations
from long_efp import run_limited, validate


KINDS = ("deep-bfs", "deep-greedy", "plato")
OPTIONAL_KINDS = ("deep-bfs-bisim", "deep-greedy-bisim", "plato-legacy")


def inventory(data, selection):
    selected = cases(data)
    if selection == "group":
        return selected
    extra = []
    present = {r["sha256"] for r in selected}
    for p in sorted((data / "efp-source").rglob("*.txt")):
        path = p.relative_to(data / "efp-source")
        if digest(p) in present:
            continue
        goals = [s.strip() for s in re.sub(r"%[^\n]*", "", p.read_text()).split(";")
                 if s.strip().startswith("goal ")]
        extra.append(dict(suite="ICAPS20", domain=path.parts[0], file=path.as_posix(),
                          source=str(p), sha256=digest(p), goals=goals))
    if selection == "family-smoke":
        families = ("Assemble", "CB_simple", "CC", "Coin_In_The_Box", "Grapevine", "SC", "SC_Multi", "correctness")
        return [next(c for c in extra if c["domain"] == f) for f in families]
    if selection == "communication":
        return [c for c in extra if c["domain"] in ("SC", "SC_Multi", "Grapevine")]
    return extra


def search(kind, case, data, out, name, sec, gib):
    runtime = data / "alternate-runtime"
    if kind.startswith("plato"):
        saved = out / "translations" / f"{name}.lp"
        theory = "plato.lp" if kind == "plato" else "old_versions/planner_multi_ent.lp"
        command = [runtime / "plato-env/bin/python", HERE / "plato_instance.py",
                   data / "efp-runtime/efp.out", runtime / "PLATO" / theory, case["source"], saved]
    else:
        method = ["-s", "BFS"] if kind.startswith("deep-bfs") else ["-s", "HFS", "-u", "SUBGOALS"]
        command = [runtime / "deep-build/bin/deep", case["source"], *method, "-c", "-r"]
        if kind.endswith("-bisim"):
            command.extend(["-b", "--bisimulation_type", "FB"])
    rec, text = run_limited(command, out / "logs" / f"{name}.search.log", sec, gib)
    if kind.startswith("plato"):
        if saved.exists():
            translated = saved.read_text()
            rec["translation_sha256"] = digest(saved)
            rec["translated_goals"] = re.findall(r"^goal\((.*)\)\.$", translated, re.M)
            if len(rec["translated_goals"]) != len(case["goals"]):
                rec.update(status="translation_error", reason="goal count differs")
                return rec
        if rec["watchdog"] or rec.get("status") == "memory":
            return rec
        if "bad_alloc" in text or "memory exhausted" in text or "MemoryError" in text:
            rec["status"] = "memory"
            return rec
        if rec["exit_code"] not in (10, 20, 30):
            rec["status"] = "error"
            return rec
        try:
            result = json.loads(text[text.index("{"):])
            rec["horizons"] = result["Calls"]
            if result["Result"] == "SATISFIABLE":
                atoms = result["Call"][-1]["Witnesses"][0]["Value"]
                steps = sorted((int(m[1]), m[2]) for a in atoms
                               if (m := re.fullmatch(r"plan\((\d+),([^(), ]+)\)", a)))
                if [x[0] for x in steps] != list(range(1, len(steps) + 1)) or len(steps) != result["Calls"] - 1:
                    raise ValueError("inconsistent incremental horizon or action indices")
                rec.update(status="solved", plan=[action for _, action in steps])
            elif result["Result"] == "UNSATISFIABLE":
                rec["status"] = "exhausted"
            else:
                rec["status"] = "error"
        except (KeyError, ValueError, IndexError) as err:
            rec.update(status="error", reason=str(err))
    elif "status" not in rec:
        match = re.search(r"Action executed:[ \t]*(.*?)\n\s*Plan length: (\d+)", text)
        count = re.search(r"Nodes expanded: (\d+)", text)
        if "Goal found :)" in text and match and count:
            plan = [s.strip() for s in match[1].split(",") if s.strip()]
            rec.update(status="solved" if len(plan) == int(match[2]) else "error",
                       expanded=int(count[1]), plan=plan)
        else:
            rec["status"] = "exhausted" if "No goal found :(" in text else "error"
    return rec


def report(out):
    files = [json.loads(r.read_text()) for r in sorted((out / "records").glob("*.json"))]
    def checked(r):
        return bool(r["replay"]) and all(c.get("status") == "valid" for c in r["replay"].values())
    meta = json.loads((out / "metadata.json").read_text())
    lines = ["# Alternative planner runs", "",
             f"Each search used one logical CPU, a {meta['seconds']} s wall limit and a "
             f"{meta['gib']} GiB address-space limit. Wall time includes native input parsing. "
             "PLATO also includes translation from the original input by EFP. Validation is outside the timer.",
             "", "| Planner | Completed | Returned a plan | Both replays valid | Rejected by a replay | Memory | Timeout | Other search outcomes |",
             "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for kind in sorted({r["planner"] for r in files}):
        group = [r for r in files if r["planner"] == kind]
        counts = [sum(r["search"]["status"] == s for r in group) for s in ("solved", "memory", "timeout")]
        invalid = sum(any(v.get("status") == "invalid" for v in r["replay"].values()) for r in group)
        lines.append(f"| {kind} | {len(group)} | {counts[0]} | {sum(map(checked, group))} | {invalid} | "
                     f"{counts[1]} | {counts[2]} | {len(group)-sum(counts)} |")
    lines += ["", "| Planner | Family | Trials | Both replays valid | Median validated wall s | "
              "Peak search RSS MiB across all trials |",
              "|---|---|---:|---:|---:|---:|"]
    for kind, family in sorted({(r["planner"], r["file"].split("/")[0]) for r in files}):
        subset = [r for r in files if r["planner"] == kind and r["file"].split("/")[0] == family]
        elapsed = [r["search"]["wall_s"] for r in subset if checked(r)]
        seconds = f"{median(elapsed):.4f}" if elapsed else "—"
        peak = max(r["search"]["max_rss_kib"] for r in subset) / 1024
        lines += [f"| {kind} | {family} | {len(subset)} | {len(elapsed)} | {seconds} | {peak:.1f} |"]
    lines += ["", "| Planner | Suite / instance | Search | Wall s | Plan length | Native GJP replay | EFP replay |",
              "|---|---|---|---:|---:|---|---|"]
    for r in files:
        s, replay = r["search"], r["replay"]
        lines.append(f"| {r['planner']} | {r['suite']}/{r['file']} | {s['status']} | {s['wall_s']:.4f} | "
                     f"{len(s['plan']) if s['status']=='solved' else '—'} | "
                     f"{replay.get('cpp',{}).get('status','—')} | {replay.get('efp',{}).get('status','—')} |")
    (out / "report.md").write_text("\n".join(lines) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--seconds", type=int, required=True)
    p.add_argument("--gib", type=int, required=True)
    p.add_argument("--cpu", type=int, required=True)
    p.add_argument("--selection", choices=("group", "family-smoke", "communication", "extra"), default="group")
    p.add_argument("--mode", nargs="+", choices=KINDS + OPTIONAL_KINDS, default=KINDS)
    p.add_argument("--max-jobs", type=int)
    p.add_argument("--run-only", nargs="+", choices=KINDS + OPTIONAL_KINDS,
                   help="Run this subset of configured modes when resuming a campaign.")
    p.add_argument("--prior-solved-in", nargs="+", type=Path,
                   help="Only time searches previously returning a plan, to use a lightly loaded lane.")
    p.add_argument("--prior-timeout-in", type=Path,
                   help="Only retry searches that timed out in an earlier campaign.")
    p.add_argument("--median-by-family", action="store_true",
                   help="Run the middle lexicographic filename in each family (index n//2).")
    p.add_argument("--gjp", type=Path)
    a = p.parse_args()
    data, out = a.data.resolve(), a.output.resolve()
    rt = data / "alternate-runtime"
    gjp = a.gjp.resolve() if a.gjp else data / "gjp-native-3600s-16g/jpm_cpp_solver"
    efp = data / "efp-runtime/run-efp"
    os.sched_setaffinity(0, {a.cpu})
    tasks = inventory(data, a.selection)
    medians = set()
    if a.median_by_family:
        for family in sorted({row["file"].split("/")[0] for row in tasks}):
            subset = sorted(row["file"] for row in tasks if row["file"].split("/")[0] == family)
            medians.add(subset[len(subset) // 2])
    for name in ("records", "search", "translations", "logs", "locks"):
        (out / name).mkdir(parents=True, exist_ok=True)
    meta = dict(seconds=a.seconds, gib=a.gib, selection=a.selection, modes=list(a.mode),
                host=platform.node(), platform=platform.platform(),
                deep_commit=subprocess.check_output(["git", "-C", rt / "deep", "rev-parse", "HEAD"], text=True).strip(),
                deep_sha256=digest(rt / "deep-build/bin/deep"),
                plato_commit=subprocess.check_output(["git", "-C", rt / "PLATO", "rev-parse", "HEAD"], text=True).strip(),
                clingo=subprocess.check_output([rt / "plato-env/bin/python", "-c", "import clingo;print(clingo.__version__)"], text=True).strip(),
                efp_sha256=digest(data / "efp-runtime/efp.out"), gjp_sha256=digest(gjp), cases=tasks)
    if (out / "metadata.json").exists() and json.loads((out / "metadata.json").read_text()) != meta:
        raise ValueError("Incompatible output metadata")
    if not (out / "metadata.json").exists():
        write_json(out / "metadata.json", meta)
    known = archived_validations(data)
    for folder in ("gjp-coin-summary-3600s-16g", "all-domain-3600s-16g"):
        for record in (data / folder / "records").glob("*.json"):
            row = json.loads(record.read_text())
            plan = row.get("search", {}).get("plan")
            if plan and row.get("replay", {}).get("efp", {}).get("status") == "valid":
                known[row["sha256"], tuple(plan)] = record
    prior = None
    if a.prior_solved_in:
        prior = {p.stem for folder in a.prior_solved_in for p in (folder / "records").glob("*.json")
                 if json.loads(p.read_text())["search"]["status"] == "solved"}
    if a.prior_timeout_in:
        prior = {p.stem for p in (a.prior_timeout_in / "records").glob("*.json")
                 if json.loads(p.read_text())["search"]["status"] == "timeout"}
    completed = 0
    # Spread short, medium and long cases across algorithms; completed records can resume independently.
    for case in tasks:
        if medians and case["file"] not in medians:
            continue
        for kind in a.mode:
            if a.run_only and kind not in a.run_only:
                continue
            key = f"{case['suite']}--{case['file'][:-4].replace('/', '--')}--{kind}"
            if prior is not None and key not in prior:
                continue
            record = out / "records" / f"{key}.json"
            with (out / "locks" / key).open("a+") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                if record.exists():
                    continue
                target = out / "search" / record.name
                if not target.exists():
                    write_json(target, search(kind, case, data, out, key, a.seconds, a.gib))
                s = json.loads(target.read_text())
                replay = {}
                if s["status"] == "solved":
                    plan = s["plan"]
                    for validator in ("cpp", "efp"):
                        if validator == "efp" and (case["sha256"], tuple(plan)) in known:
                            replay[validator] = dict(status="valid", archived_record=str(known[case["sha256"], tuple(plan)]))
                        else:
                            replay[validator] = validate(case, validator, plan, efp, gjp, out / "logs" / f"{key}.{validator}.log", a.seconds, a.gib)
                            if validator == "efp" and replay[validator]["status"] == "valid":
                                known[case["sha256"], tuple(plan)] = record
                write_json(record, dict(**case, cpu=a.cpu, planner=kind, search=s, replay=replay))
                print(key, s["status"], round(s["wall_s"], 4), [v["status"] for v in replay.values()], flush=True)
                report(out)
                completed += 1
                if a.max_jobs and completed >= a.max_jobs:
                    return
    report(out)


if __name__ == "__main__":
    main()
