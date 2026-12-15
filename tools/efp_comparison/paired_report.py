"""Summarize medians of three independent executions per source and policy."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median


def summarize(directory):
    grouped = defaultdict(list)
    for path in (directory/"records").glob("*.json"):
        row = json.loads(path.read_text())
        grouped[row["key"]].append(row)
    result = {}
    for key, samples in sorted(grouped.items()):
        if sorted(row["trial"] for row in samples) != [1,2,3]:
            continue
        row = samples[0]
        domain = row["file"].split("/")[0]
        result[key] = dict(domain=domain, mode=row["method"], file=row["file"], suite=row["suite"])
        for planner in ("gjp","efp"):
            vals = [r[planner] for r in samples]
            result[key][planner] = dict(wall=median(v["wall_s"] for v in vals),
                search=median(v["search_time"] for v in vals),
                init=median(v.get("initial_s", 0) for v in vals),
                residual=median(v["wall_s"] - v["search_time"] - v.get("initial_s", 0) for v in vals),
                expanded=vals[0]["expanded"], length=len(vals[0]["plan"]))
        result[key]["ratio"] = result[key]["efp"]["wall"] / result[key]["gjp"]["wall"]
        result[key]["clock_inversions"] = sum(r["efp"]["search_time"]+r["efp"]["initial_s"] >
                                             r["efp"]["wall_s"] for r in samples)
        if "before" in row:
            result[key]["swap_samples"] = sum(any(r["before"][k] != r["after"][k]
                for k in ("pswpin","pswpout")) for r in samples)
    return result


def table(rows):
    lines = ["| Domain | Policy | Pairs | GJP faster | GJP wall (ms) | EFP wall (ms) | "
             "EFP/GJP paired ratio | GJP search (ms) | EFP search (ms) | EFP initial build (ms) |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    groups = defaultdict(list)
    for row in rows.values():
        groups[row["domain"],row["mode"]].append(row)
        groups["All",row["mode"]].append(row)
    for (domain, mode), group in sorted(groups.items(), key=lambda i:(i[0][0]=="All",i[0])):
        def ms(solver, field):
            return f"{1000*median(r[solver][field] for r in group):,.3f}"
        lines.append(f"| {domain} | {mode} | {len(group)} | {sum(r['ratio']>1 for r in group)} | "
                     f"{ms('gjp','wall')} | {ms('efp','wall')} | {median(r['ratio'] for r in group):.2f}× | "
                     f"{ms('gjp','search')} | {ms('efp','search')} | {ms('efp','init')} |")
    return lines


def report(directory, extra=None, output=None):
    rows = summarize(directory)
    if len(rows) != len(json.loads((directory/"cohort.json").read_text())["eligible"]):
        raise ValueError("Matched trials incomplete")
    destination = output or directory
    destination.mkdir(parents=True, exist_ok=True)
    if extra:
        additional = summarize(extra)
        if (len(additional) != len(json.loads((extra/"cohort.json").read_text())["eligible"])
                or additional.keys() & rows.keys()):
            raise ValueError("Additional cohort incomplete or overlaps first cohort")
        rows.update(additional)
    (destination/"case-medians.json").write_text(json.dumps(rows, indent=2)+"\n")
    controls = all("swap_samples" in r for r in rows.values())
    title = "Matched launchers and compiler optimization" if controls else "Usual planner entry points"
    threshold = json.loads((directory/"metadata.json").read_text()).get("minimum_primary_wall")
    cohort = ("all file/policy combinations solved and cross-validated by both planners" if extra else
              f"jointly solved and cross-validated pairs whose primary EFP search took at least {threshold:g} seconds"
              if threshold is not None else
              "jointly solved and cross-validated file/policy pairs whose primary stock EFP search took under 10 seconds")
    lines = ["# " + title, "",
             f"These rows cover {cohort}. Three independent process executions per solver "
             "ran in alternating order on logical CPU 14 under WSL2. Every repeat reproduced its "
             "previously validated plan. Each instance contributes the median of its trials. The ratio "
             "column is the median of the per-instance EFP/GJP wall-time ratios.", ""]
    lines += table(rows)
    lines += ["", "## Timing phases", "",
              "GJP's internal timer includes engine construction and search after parsing. Stock EFP "
              "reports initial-model construction and subsequent search in separate timers. Their wall "
              "residuals include process and launcher startup, input parsing, teardown and any "
              "unscheduled time. Replay is excluded from all timing cells.", ""]
    def ms(solver, field):
        return f"{1000 * median(r[solver][field] for r in rows.values()):.3f}"
    lines += [f"Median residual was {ms('gjp','residual')} ms for GJP and {ms('efp','residual')} ms for EFP. "
              f"Median internal search was {ms('gjp','search')} ms for GJP and {ms('efp','search')} ms for EFP."]
    inversions = sum(r["clock_inversions"] for r in rows.values())
    if inversions:
        lines += ["", f"In {inversions} stock EFP trial(s) its internally reported initial and search times "
                  "exceeded the enclosing monotonic wall time. The pinned EFP uses system_clock internally, "
                  "which can be adjusted by the host. All speed ratios use the monotonic process measurements."]
    if controls:
        lines += ["", "Both planners used GNU 13.3.0 at -O1 and separate fresh processes run through the "
                  "same pinned Bubblewrap launcher. GJP was built in Release mode with assertions disabled. "
                  f"System swap counters changed during {sum(r['swap_samples'] for r in rows.values())} "
                  f"of {3*len(rows)} paired samples."]
    else:
        lines += ["", "GJP used its native Release (-O3) binary and stock EFP its pinned -O1 build "
                  "inside Bubblewrap. Sub-millisecond differences and startup overhead require the "
                  "separate matched-launcher, matched-optimization timing control."]
    lines += ["", "## Cases with lower EFP wall time", ""]
    slower = sorted([r for r in rows.values() if r["ratio"]<1],key=lambda r:r["ratio"])
    if slower:
        for r in slower:
            g,e = r["gjp"],r["efp"]
            lines.append(f"- {r['suite']}/{r['file']} ({r['mode']}), GJP {1000*g['wall']:.3f} ms "
                         f"versus EFP {1000*e['wall']:.3f} ms. Internal search {1000*g['search']:.3f} "
                         f"versus {1000*e['search']:.3f} ms. Expanded {g['expanded']} versus {e['expanded']}.")
    else:
        lines.append("GJP had lower three-trial median wall time on every eligible pair.")
    (destination/"REPORT.md").write_text("\n".join(lines)+"\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--extra", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    report(args.directory, args.extra, args.output)
