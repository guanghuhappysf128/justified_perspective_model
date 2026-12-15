"""Report paired EFP and GJP searches and cross-validation from a run directory."""

import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
from statistics import median


PLANNERS = ("efp", "gjp")
SUITES = ("ICAPS20", "deep")
DOMAIN_NAMES = {"assembly": "Assembly", "cc": "CC", "coin": "Coin in the Box"}


def _validated(record):
    return not _validation_failure(record)


def _median(values):
    return median(values) if values else None


def _ratio(efp_s, gjp_s):
    return gjp_s / efp_s if efp_s > 0 else None


def _summarize(pairs):
    paired = [p for p in pairs if all(_validated(p.get(planner)) for planner in PLANNERS)]
    times = {
        planner: [p[planner]["search"]["wall_s"] for p in paired]
        for planner in PLANNERS
    }
    ratios = [_ratio(e, g) for e, g in zip(times["efp"], times["gjp"])]
    result = {
        "instances": len(pairs),
        "both_valid": len(paired),
        "median_gjp_over_efp": None if None in ratios else _median(ratios),
    }
    for planner in PLANNERS:
        records = [p[planner] for p in pairs if planner in p]
        result[planner] = {
            "records": len(records),
            "solved": sum(r["search"]["status"] == "solved" for r in records),
            "validated": sum(_validated(r) for r in records),
            "paired_median_wall_s": _median(times[planner]),
        }
    return result


def _number(value):
    return "—" if value is None else f"{value:.4g}"


def _table(lines, headers, rows):
    lines.append("| " + " | ".join(headers) + " |")
    lines.append("|" + "---|" * len(headers))
    for row in rows:
        cells = [str(x).replace("|", r"\|").replace("\n", " ") for x in row]
        lines.append("| " + " | ".join(cells) + " |")
    lines.append("")


def _summary_row(label, domain, summary):
    def counts(planner):
        data = summary[planner]
        return f"{data['solved']} / {data['validated']}"

    return [
        label, domain, summary["instances"], counts("efp"), counts("gjp"),
        summary["both_valid"], _number(summary["efp"]["paired_median_wall_s"]),
        _number(summary["gjp"]["paired_median_wall_s"]), _number(summary["median_gjp_over_efp"]),
    ]


def _search_cells(record):
    if record is None:
        return ["missing", "—", "—", "—"]
    search = record["search"]
    replay = record["replay"]
    checks = (" / ".join(replay.get(p, {}).get("status", "missing") for p in PLANNERS)
              if replay or search["status"] == "solved" else "—")
    steps = len(search["plan"]) if isinstance(search.get("plan"), list) else "—"
    return [search["status"], checks, _number(search["wall_s"]), steps]


def _instance_order(key):
    suite, domain, filename = key
    parts = re.split(r"(\d+)", filename)
    return SUITES.index(suite), domain, [int(x) if x.isdigit() else x for x in parts]


def _read_pairs(records, cases=()):
    pairs = defaultdict(dict)
    for case in cases:
        pairs[(case["suite"], case["domain"], case["file"])] = {}
    for path in sorted(records.glob("*.json")):
        record = json.loads(path.read_text())
        key = record["suite"], record["domain"], record["file"]
        planner = record["planner"]
        if key[0] not in SUITES or planner not in PLANNERS:
            raise ValueError(f"Unknown suite or planner in {path.name}")
        if planner in pairs[key]:
            raise ValueError(f"Duplicate {planner} search record for {key!r}")
        seconds = record["search"]["wall_s"]
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError(f"Invalid search wall time in {path.name}")
        pairs[key][planner] = record
    return pairs


def _cohorts(pairs):
    for suite in SUITES:
        keys = [k for k in pairs if k[0] == suite]
        for domain in sorted({k[1] for k in keys}):
            yield suite, domain, [k for k in keys if k[1] == domain]
        yield suite, None, keys
    yield None, None, list(pairs)


def _labels(suite, domain):
    if domain is None:
        return f"**{suite or 'Both suites'}**", "**All domains**"
    name = "CoinBox_Rich" if (suite, domain) == ("deep", "coin") else DOMAIN_NAMES.get(domain, domain)
    return suite, name


def _validation_failure(record):
    if record is None:
        return "missing record"
    search = record["search"]
    if search["status"] != "solved":
        return f"search {search['status']}"
    if not isinstance(search.get("plan"), list):
        return "missing plan"
    return ", ".join(
        f"{validator.upper()} replay {record['replay'].get(validator, {}).get('status', 'missing')}"
        for validator in PLANNERS if record["replay"].get(validator, {}).get("status") != "valid"
    )


def _repeat_section(lines, pairs, repeats):
    cases = {}
    for key in sorted(pairs, key=_instance_order):
        if not all(_validated(pairs[key].get(p)) for p in PLANNERS):
            continue
        trials = [pairs[key]] + [r.get(key, {}) for r in repeats]
        problems = []
        for number, trial in enumerate(trials[1:], start=2):
            for planner in PLANNERS:
                failure = _validation_failure(trial.get(planner))
                if failure:
                    problems.append(f"Trial {number} ({planner.upper()} candidate) — {failure}")
        times = {}
        for planner in PLANNERS:
            times[planner] = (median(t[planner]["search"]["wall_s"] for t in trials)
                              if not problems else None)
        cases[key] = {
            "suite": key[0], "domain": key[1], "file": key[2], "problems": problems,
            "median_wall_s": times, "gjp_over_efp": _ratio(times["efp"], times["gjp"]) if not problems else None,
        }

    lines.extend(["## Three-trial paired search times", "",
                  "The repeat cohort includes every instance for which both initial plans passed both replays. "
                  "An instance contributes timings only if both planners also solve it and both validators "
                  "accept both plans in each of the two additional trials. For each complete instance, "
                  "the table uses each planner’s median search time across its three trials. "
                  "The suite and domain rows give the medians of those per-instance times and of "
                  "their GJP/EFP ratios.", ""])
    summaries, rows = [], []
    for suite, domain, keys in _cohorts(pairs):
        eligible = [cases[k] for k in keys if k in cases]
        complete = [case for case in eligible if not case["problems"]]
        times = {p: _median([c["median_wall_s"][p] for c in complete]) for p in PLANNERS}
        ratios = [c["gjp_over_efp"] for c in complete]
        ratio = None if None in ratios else _median(ratios)
        omitted = len(eligible) - len(complete)
        summaries.append({
            "suite": suite, "domain": domain, "eligible": len(eligible), "complete": len(complete),
            "omitted": omitted, "median_wall_s": times, "median_gjp_over_efp": ratio,
        })
        rows.append([*_labels(suite, domain), len(eligible), len(complete), omitted,
                     _number(times["efp"]), _number(times["gjp"]), _number(ratio)])
    _table(lines, ["Suite", "Domain", "Eligible", "Complete", "Omitted", "EFP median (s)",
                   "GJP median (s)", "Median GJP/EFP"], rows)
    _table(lines, ["Suite", "Instance", "Trial outcome", "EFP 3-trial median (s)",
                   "GJP 3-trial median (s)", "GJP/EFP"], [
                       [case["suite"], f"`{case['file']}`", ". ".join(case["problems"]) or "Complete",
                        _number(case["median_wall_s"]["efp"]), _number(case["median_wall_s"]["gjp"]),
                        _number(case["gjp_over_efp"])]
                       for case in cases.values()
                   ])
    return {"repeated_summary": summaries, "repeated_instances": list(cases.values())}


def _extended_section(run, lines):
    extended = []
    rows = []
    for path in sorted((run / "extended-replays").glob("*.json")):
        record = json.loads(path.read_bytes())
        parent_name = record["parent_record"]
        if Path(parent_name).name != parent_name:
            raise ValueError(f"Expected a primary record filename in {path.name}")
        parent_data = (run / "records" / parent_name).read_bytes()
        if hashlib.sha256(parent_data).hexdigest() != record["parent_record_sha256"]:
            raise ValueError(f"Primary record checksum differs for {path.name}")
        parent = json.loads(parent_data)
        if record["plan"] != parent["search"].get("plan") or record["source_sha256"] != parent["sha256"]:
            raise ValueError(f"Primary source or plan differs for {path.name}")
        primary = parent["replay"]["efp"]
        native = record["native_replay"]
        extended.append({
            **record, "suite": parent["suite"], "domain": parent["domain"], "file": parent["file"],
            "planner": parent["planner"], "primary_native_replay": primary,
            "record_file": path.relative_to(run).as_posix(),
        })
        rows.append([
            parent["suite"], f"`{parent['file']}`", parent["planner"].upper(),
            len(record["plan"]), primary["status"], _number(primary["wall_s"]), record["seconds"],
            record["memory_gib"], native["status"], _number(native["wall_s"]),
        ])
    if extended:
        n_valid = sum(record["native_replay"]["status"] == "valid" for record in extended)
        lines.extend(["## Extended native EFP replays", "",
                      "These follow-up checks replay the same candidate plan against the same source "
                      "with a separate time and address-space limit. "
                      f"EFP validated {n_valid} of {len(extended)} candidates under these limits. "
                      "The coverage and paired-search tables above use the original validation limits. "
                      "[Extended replay records and logs](extended-replays/)", ""])
        _table(lines, ["Suite", "Instance", "Plan from", "Steps", "Initial EFP replay", "Initial (s)",
                       "New cap (s)", "New cap (GiB)", "Extended EFP replay", "Extended (s)"], rows)
    return extended


def write_report(run: Path) -> Path:
    run = Path(run)
    metadata = json.loads((run / "metadata.json").read_text())
    pairs = _read_pairs(run / "records", metadata.get("cases", []))

    domain_rows = []
    summaries = []
    for suite, domain, keys in _cohorts(pairs):
        summary = _summarize([pairs[k] for k in keys])
        summaries.append({"suite": suite, "domain": domain, **summary})
        domain_rows.append(_summary_row(*_labels(suite, domain), summary))

    cpus = metadata["cpus"]
    if isinstance(cpus, list):
        cpus = ", ".join(map(str, cpus))
    hardware = []
    if metadata.get("cpu_model"):
        hardware.append(f"The host used a {metadata['cpu_model']} processor.")
    if metadata.get("platform"):
        hardware.append(f"The recorded platform was `{metadata['platform']}`.")
    lines = [
        "# EFP and GJP search comparison", "",
        "The ICAPS20 suite contains original EFP benchmark instances. The deep suite adds distinct "
        "instances from the deep benchmark collection. "
        "Selection uses a common-knowledge goal (`C`) plus the ICAPS20 Assembly comparison case, "
        "whose goals are `B(a, assemble)` and `B(b, assemble)`.", "",
        "GJP runs BFSdc on a domain-specific translation of the input. Native EFP runs BFS with "
        "`-check_visited` on the original input. Search time is end-to-end wall time from process "
        "launch to exit, including startup, input loading, search and output. Each returned plan "
        "is replayed independently in fresh EFP and GJP processes outside the search timer.", "",
        f"Each primary search and replay had limits of {metadata['timeout_s']} s wall time and "
        f"{metadata['memory_gib']} GiB of address space per process. Each process ran on one "
        f"of the assigned logical CPUs ({cpus}). "
        f"The coverage table uses {metadata.get('reps', 1)} initial trial per planner and instance. "
        + " ".join([*hardware, "[Run metadata](metadata.json)"]), "",
        "## Coverage and paired search times", "",
        "Each planner column gives the number of searches that returned a plan and the number "
        "whose plan both EFP and GJP validated. A paired instance requires both planners to "
        "return a plan and all four replays to pass. The time medians use only these paired "
        "instances and exclude replay time. The last column is the median of the per-instance "
        "GJP/EFP wall-time ratios. A value above 1 means GJP took longer.", "",
    ]
    _table(lines, ["Suite", "Domain", "Instances", "EFP solved / validated", "GJP solved / validated",
                   "Paired instances", "EFP median (s)", "GJP median (s)", "Median GJP/EFP"], domain_rows)
    lines.extend(["## Individual searches", "",
                  "Replay statuses appear in EFP / GJP order for each candidate plan. "
                  "Search time includes every recorded outcome. A missing entry means the run "
                  "directory contains no record for that planner on that instance.", ""])

    details = []
    instance_rows = []
    for key in sorted(pairs, key=_instance_order):
        suite, domain, filename = key
        pair = pairs[key]
        efp, gjp = (pair.get(p) for p in PLANNERS)
        ratio = (_ratio(efp["search"]["wall_s"], gjp["search"]["wall_s"])
                 if _validated(efp) and _validated(gjp) else None)
        details.append({"suite": suite, "domain": domain, "file": filename,
                        "efp": efp, "gjp": gjp, "paired_gjp_over_efp": ratio})
        instance_rows.append([suite, f"`{filename}`", *_search_cells(efp), *_search_cells(gjp), _number(ratio)])
    _table(lines, ["Suite", "Instance", "EFP search", "Replay of EFP plan", "EFP (s)", "EFP steps",
                   "GJP search", "Replay of GJP plan", "GJP (s)", "GJP steps", "GJP/EFP"], instance_rows)
    results = {"metadata": metadata, "summary": summaries, "instances": details}
    repeat_dirs = [run / f"repeat-{i}" / "records" for i in (2, 3)]
    if all(d.is_dir() for d in repeat_dirs):
        results.update(_repeat_section(lines, pairs, [_read_pairs(d) for d in repeat_dirs]))
    if (run / "extended-replays").is_dir():
        results["extended_replays"] = _extended_section(run, lines)
    report = run / "report.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    with (run / "results.json").open("w", encoding="utf-8") as out:
        json.dump(results, out, indent=2)
        out.write("\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    print(write_report(parser.parse_args().run))
