"""Summarize validated pairs of an alternative planner and GJP on identical source bytes."""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median


def records(directory):
    return [json.loads(p.read_text()) for p in sorted((directory / "records").glob("*.json"))]


def valid(r):
    return r["search"]["status"] == "solved" and all(
        r.get("replay", {}).get(method, {}).get("status") == "valid" for method in ("cpp", "efp"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gjp", type=Path)
    parser.add_argument("alt", type=Path)
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    gjp = {}
    for row in records(a.gjp):
        if row.get("planner", "gjp") == "gjp":
            method = row.get("algorithm", row.get("method"))
            gjp[row["sha256"], "bfs" if method == "bfsdc" else method] = row
    metadata = json.loads((a.alt / "metadata.json").read_text())
    communication = metadata["selection"] == "communication"
    label = "PLATO" if communication else "Deep"
    prefix = "plato" if communication else "deep"
    rows = [r for r in records(a.alt) if r["planner"].startswith(prefix)]
    overlay = a.alt / "adjudication.json"
    extra_valid = set()
    if overlay.exists():
        for item in json.loads(overlay.read_text())["entries"].values():
            if item["independently_valid"]:
                extra_valid.add((item["sha256"], item["planner"], tuple(item["plan"])))
    def verified(r):
        return valid(r) or (r["sha256"], r["planner"], tuple(r["search"].get("plan", ()))) in extra_valid
    out = [f"# {label} and C++ GJP wall times", "",
           f"Each pair uses the same source checksum. Timings are fresh-process wall times in seconds. The independent count includes plans accepted by GJP and EFP in its default or optimized Kripke representation. The default-agreement column requires EFP's default representation. Ratios divide {label} time by GJP time. A value above one means GJP finished sooner. {label} used {metadata['seconds']} s and {metadata['gib']} GiB per run.", "",
           f"| Search | {label} attempted | Default agreement | Independent | Memory | Timeout | Pairs timed | {label} faster | Median GJP s | Median {label} s | Median paired ratio |",
           "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    pairs = []
    for mode in sorted({r["planner"] for r in rows}):
        algo = "greedy" if mode.startswith("deep-greedy") else "bfs"
        selected = [r for r in rows if r["planner"] == mode]
        following = [(gjp[r["sha256"], algo], r) for r in selected
                     if verified(r) and (r["sha256"], algo) in gjp and valid(gjp[r["sha256"], algo])]
        counts = Counter(r["search"]["status"] for r in selected)
        native = [g["search"]["wall_s"] for g, r in following]
        deep = [r["search"]["wall_s"] for g, r in following]
        ratios = [d/g for d, g in zip(deep, native)]
        stats = " | ".join(f"{median(v):.4f}" if v else "—" for v in (native, deep, ratios))
        out += [f"| {mode} | {len(selected)} | {sum(map(valid, selected))} | {sum(map(verified, selected))} | {counts['memory']} | {counts['timeout']} | {len(following)} | {sum(r < 1 for r in ratios)} | {stats} |"]
        pairs.extend(following)
    if pairs:
        cpus = sorted({(g["cpu"], r["cpu"]) for g, r in pairs})
        out += ["", "The paired runs used logical CPUs " + ", ".join(f"{g} / {r}" for g, r in cpus) + " (GJP / alternative)."]
    out += ["", f"| Search | Source file | GJP s | {label} s | Ratio | GJP length | {label} length |",
            "|---|---|---:|---:|---:|---:|---:|"]
    for g, r in pairs:
        gs, ds = g["search"], r["search"]
        out += [f"| {r['planner']} | {r['suite']}/{r['file']} | {gs['wall_s']:.5f} | {ds['wall_s']:.5f} | "
                f"{ds['wall_s']/gs['wall_s']:.2f} | {len(gs['plan'])} | {len(ds['plan'])} |"]
    a.output.write_text("\n".join(out) + "\n")


if __name__ == "__main__":
    main()
