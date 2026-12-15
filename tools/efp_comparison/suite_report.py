"""Join the validated experiment records by input SHA and produce a wall-time report."""
from collections import Counter
from pathlib import Path
from statistics import median
import argparse
import json

from all_domains import inventory
from compare import DEFAULT_DATA, write_json


def read(path):
    return json.loads(path.read_text())


def decision(search, replay):
    if search["status"] != "solved":
        return search["status"]
    if any(r["status"] == "invalid" for r in replay.values()):
        return "rejected"
    if not {"cpp","efp"} <= replay.keys() or any(r["status"] != "valid" for r in replay.values()):
        return "unverified"
    return "valid"


def communication_comparison(data):
    runs = {}
    for label,directory in (("GJP","gjp-communication-30s-1g"),("PLATO","alt-plato-communication-30s-cpu1")):
        for path in (data/directory/"records").glob("*.json"):
            r = read(path)
            if label=="GJP" and r["method"]!="bfs":
                continue
            outcome=decision(r["search"],r.get("replay",{}))
            runs.setdefault(r["sha256"],{})[label]=(outcome,r["search"]["wall_s"])
    lines=["","## Independent ASP comparison on communication goals","",
           "The 45 original Grapevine and Selective Communication files have individual or nested goals. PLATO and GJP BFS each use a 30 s wall limit and 1 GiB address-space limit on logical CPU 1. PLATO wall time includes conversion of the original input to its ASP facts. Validators use the original file. [PLATO records](../alt-plato-communication-30s-cpu1/records/) and [GJP records](../gjp-communication-30s-1g/records/).","",
           "| Planner | Completed / 45 | Valid | Exhausted | Time | Memory | Rejected | Other |",
           "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for label in ("GJP","PLATO"):
        counts=Counter(r[label][0] for r in runs.values() if label in r)
        keys=["valid","exhausted","timeout","memory","rejected"]
        lines.append("| "+" | ".join(map(str,[label,sum(counts.values()),*[counts[k] for k in keys],
                                              sum(v for k,v in counts.items() if k not in keys)]))+" |")
    pairs=[(r["GJP"][1],r["PLATO"][1]) for r in runs.values()
           if all(k in r and r[k][0]=="valid" for k in ("GJP","PLATO"))]
    if pairs:
        a,b=zip(*pairs)
        lines.extend(["",f"Among {len(a)} jointly validated files, median process wall was {median(a):.5f} s for GJP and {median(b):.5f} s for PLATO. GJP finished sooner on {sum(x<y for x,y in pairs)} of these pairs."])
    full=data/"alt-plato-communication-3600s-16g"
    if (full/"selection.md").is_file():
        records = [read(path) for path in (full/"records").glob("*.json")]
        valid = sum(decision(r["search"], r["replay"]) == "valid" for r in records)
        lines.extend(["",f"At 3,600 s and 16 GiB, PLATO returned {valid} validated plans in {len(records)} completed runs. The 20 selected files include all 17 pilot successes and the middle filename in each of the three sorted benchmark directories. The table reports those three prespecified cases. [Selection and complete follow-up records](../alt-plato-communication-3600s-16g/selection.md).","",
                      "| Median input | PLATO outcome | PLATO wall s | GJP BFS wall s (full budget) |",
                      "|---|---|---:|---:|"])
        for family in ("Grapevine","SC","SC_Multi"):
            inputs=sorted((data/"efp-source"/family).rglob("*.txt"))
            file=str(inputs[len(inputs)//2].relative_to(data/"efp-source"))
            stub=file[:-4].replace("/","--")
            path=full/"records"/f"ICAPS20--{stub}--plato.json"
            jp=data/"all-domain-3600s-16g/records"/f"gjp--{stub}--bfs.json"
            if path.exists() and jp.exists():
                r=read(path)
                lines.append(f'| {file} | {decision(r["search"],r["replay"])} | {r["search"]["wall_s"]:.3f} | {read(jp)["search"]["wall_s"]:.5f} |')
        if (full/"fixed-plan-diagnostic").is_dir():
            lines.extend(["","For the SC_Multi median, a separate ASP check fixed each action in GJP's eight-step plan and removed the now-redundant action-choice generator. The remaining PLATO rules accepted the full plan in 0.41 s and rejected the last-action-omitted control in 0.33 s. Forcing the same actions while keeping the generic generator active hit a 120 s diagnostic deadline. The table above times the unrestricted stock search. [Fixed-plan diagnostic](../alt-plato-communication-3600s-16g/fixed-plan-diagnostic/)."])
    return lines


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--output", type=Path)
    p.add_argument("--require-complete", action="store_true", help="Fail if any planned benchmark row is missing")
    args = p.parse_args()
    data = args.data.resolve()
    out = args.output or data / "planner-comparison"
    out.mkdir(parents=True, exist_ok=True)
    primary, extra = inventory(data)
    all_cases = primary+extra
    records = {}
    def enter(r, planner, path):
        key = (r["sha256"],planner)
        if key in records:
            raise ValueError(f"duplicate run for {key}")
        search, replay = r["search"],r.get("replay",{})
        records[key] = dict(result=decision(search,replay), wall_s=search["wall_s"],
                            expanded=search.get("expanded"), length=len(search["plan"]) if search["status"]=="solved" else None,
                            path=str(path.relative_to(data)), replay={k:v["status"] for k,v in replay.items()})
    for directory,source in (("gjp-coin-summary-3600s-16g","GJP"),("gjp-native-3600s-16g","GJP-history"),
                             ("efp-3600s-16g","EFP"),("all-domain-3600s-16g",None),
                             ("alt-3600s-16g","alternate")):
        for path in sorted((data/directory/"records").glob("*.json")):
            r = read(path)
            if source=="alternate":
                planner=r["planner"].replace("deep-","Deep ").replace("plato","PLATO")
            else:
                method=r.get("method",r.get("algorithm","")).replace("bfsdc","bfs")
                planner=f'{source or r["planner"].upper()} {method}'
            enter(r,planner,path)
    fixtures = sorted((data/"efp-extra-fixture-audit").glob("*-3600s-16g/results.json"),
                      key=lambda path:path.stat().st_mtime)
    for path in fixtures[-1:]:
        for r in read(path)["records"]:
            for method in ("bfs","greedy"):
                for engine,planner in (("cpp","GJP"),("efp","EFP")):
                    search=r[method][engine].copy()
                    if engine=="cpp":
                        search["status"]={"SUCC":"solved","MEMORYOUT":"memory","TIMEOUT":"timeout",
                                          "UNSOLVED":"exhausted"}.get(search.get("running"),search.get("status","error"))
                    enter(dict(sha256=r["sha256"],search=search,replay=r[method].get(engine+"_replays",{})),
                          planner+" "+method,path)
    adjudication = data/"alt-3600s-16g/adjudication.json"
    if adjudication.exists():
        for item in read(adjudication)["entries"].values():
            if item["default_agreement"] or not item["independently_valid"]: continue
            record=records[item["sha256"],item["planner"].replace("deep-","Deep ")]
            original=read(data/record["path"])
            if (original["search"]["plan"]!=item["plan"] or
                any(item["checks"][k]["status"]!="valid" for k in ("gjp","deep","efp_kripke_opt"))):
                raise ValueError(f"Inconsistent adjudication for {item['file']}")
            record["default_result"]=record["result"]
            record["result"]="valid"
            record["replay"]["efp_kripke_opt"]="valid"
            record["adjudication"]=str(adjudication.relative_to(data))
    methods = ["GJP bfs","GJP greedy","EFP bfs","EFP greedy","Deep bfs","Deep greedy","PLATO"]
    results = []
    for c in all_cases:
        family=c["file"].split("/")[0]
        results.append(dict(suite=c["suite"],file=c["file"],family=family,sha256=c["sha256"],
                            original_comparison=c in primary,
                            runs={m:v for (sha,m),v in records.items() if sha==c["sha256"]}))
    if args.require_complete:
        pending=[]
        for r in results:
            expected=methods[:4]+(methods[4:6]+["GJP-history bfs","GJP-history greedy"] if r["original_comparison"] else [])
            pending.extend((r["file"],mode) for mode in expected if mode not in r["runs"])
        for directory,expected in (("alt-deep-extra-5s-1g",166),("alt-plato-communication-30s-cpu1",45),
                                   ("alt-plato-communication-3600s-16g",20),("gjp-communication-30s-1g",90)):
            count=len(list((data/directory/"records").glob("*.json")))
            if count!=expected: pending.append((directory,f"{count}/{expected}"))
        if pending: raise ValueError(f"Campaign incomplete: {pending}")
    write_json(out/"instances.json",results)
    note = ["# Native GJP planner comparison","",
        "Each main timed search starts a fresh process on one pinned WSL CPU, with a 3,600 s wall deadline and a 16 GiB virtual address-space cap. Timings exclude independent replay. GJP uses breadth-first search with duplicate detection or greedy search with an unsatisfied-goal count. EFP and Deep use their native BFS and subgoal heuristics. PLATO uses incremental ASP horizons. Validated plans pass C++ GJP and the pinned stock EFP on the original input. Where EFP's default POSSIBILITIES replay disagrees with both Deep and GJP, the report also counts exact plans accepted by EFP's KRIPKE_OPT evaluator. These cases retain every validator outcome in the instance records.","",
        "## Original common-operator comparison","",
        "The 32 files comprise 21 from ICAPS20 and 11 additions from Deep. Assembly uses the common operator in an action precondition. The other selected files use it in their goals. GJP, EFP and Deep cover the complete cohort. Stock PLATO has three full-budget diagnostic cases here because its common-reachability evaluation failed the Assembly control. The separate 45-file communication experiment covers its individual and nested goals.","",
        "| Search | Completed / 32 | Valid | Memory | Timeout | Exhausted | Rejected | Other |",
        "|---|---:|---:|---:|---:|---:|---:|---:|"]
    group=[r for r in results if r["original_comparison"]]
    for m in methods+["GJP-history bfs","GJP-history greedy"]:
        counts=Counter(r["runs"][m]["result"] for r in group if m in r["runs"])
        named=["valid","memory","timeout","exhausted","rejected"]
        note.append("| " + " | ".join(map(str,[m,sum(counts.values()),*[counts[k] for k in named],
                                                 sum(v for k,v in counts.items() if k not in named)]))+" |")
    note.extend(["","## Coverage across the full input collection","",
        "Cells give validated solves / completed runs. ICAPS20 contributes 96 files across the six benchmark directories and eight diagnostic fixtures in two additional directories. Deep contributes 11 additional common-goal problems. Individual input outcomes, including missing configurations and validation failures, are in [instances.json](instances.json).","",
        "| Suite / directory | Files | "+" | ".join(methods[:4])+" |",
        "|---|---:|---:|---:|---:|---:|"])
    for suite,family in sorted({(r["suite"],r["family"]) for r in results}):
        rows=[r for r in results if (r["suite"],r["family"])==(suite,family)]
        values=[]
        for m in methods[:4]:
            outcomes=[r["runs"][m]["result"] for r in rows if m in r["runs"]]
            values.append(f'{outcomes.count("valid")}/{len(outcomes)}')
        note.append("| "+" | ".join([suite+" / "+family,str(len(rows)),*values])+" |")
    note.extend(["","| Full collection | Completed / 115 | Returned plan | Valid | Memory | Timeout | Exhausted | Rejected | Other |",
                 "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
    for method in methods[:4]:
        done=[r["runs"][method] for r in results if method in r["runs"]]
        counts=Counter(r["result"] for r in done)
        cols=["valid","memory","timeout","exhausted","rejected"]
        note.append("| "+" | ".join(map(str,[method,len(done),sum(r["length"] is not None for r in done),
                    *[counts[k] for k in cols],sum(v for k,v in counts.items() if k not in cols)]))+" |")
    controlled = data/"gjp-efp-paired-all-shared/case-medians.json"
    if controlled.is_file():
        pairs = read(controlled).values()
        note.extend(["","## Repeated wall times on the common-operator benchmarks","",
                     "Each planner ran three times on the same core with the same compiler optimization and launcher. The table includes every file that both planners solved and validated for that policy. Each input contributes its median process wall time. [Measurements by domain and timing phase](../gjp-efp-paired-all-shared/REPORT.md).","",
                     "| Policy | Shared files | GJP faster | GJP median ms | EFP median ms | Median per-file EFP/GJP |",
                     "|---|---:|---:|---:|---:|---:|"])
        for policy in ("bfs", "greedy"):
            wall = [(r["gjp"]["wall"], r["efp"]["wall"]) for r in pairs if r["mode"] == policy]
            if wall:
                gjp, efp = zip(*wall)
                note.append(f"| {policy} | {len(wall)} | {sum(a < b for a,b in wall)} | "
                            f"{1000*median(gjp):.3f} | {1000*median(efp):.3f} | "
                            f"{median(b/a for a,b in wall):.2f}× |")
    note.extend(["","## Single-run wall times across the collection","",
        "Each row compares two planners on the exact same set of doubly validated inputs. Medians are process wall seconds. The median ratio is computed separately per file before taking the median. Counts of faster GJP runs use one timed process per configuration and include process startup.","",
        "| Cohort | Pair | Shared | GJP median s | Other median s | Median other/GJP | Faster GJP |",
        "|---|---|---:|---:|---:|---:|---:|"])
    details=[]
    for label,cohort in [("32 group files",group),("All 115 files",results)]:
        for m in methods[2:]:
            if label=="All 115 files" and not m.startswith("EFP"): continue
            ours="GJP greedy" if m.endswith("greedy") else "GJP bfs"
            matched=[]
            for r in cohort:
                a,b=r["runs"].get(ours),r["runs"].get(m)
                if a and b and a["result"]==b["result"]=="valid":
                    matched.append((a["wall_s"],b["wall_s"]))
                    if a["wall_s"]>b["wall_s"]: details.append((label,ours,m,r["file"],a,b))
            if matched:
                a,b=zip(*matched)
                note.append(f"| {label} | {ours} vs {m} | {len(a)} | {median(a):.5f} | {median(b):.5f} | "
                            f"{median(y/x for x,y in matched):.2f}× | {sum(x<y for x,y in matched)} |")
    write_json(out/"slower-instances.json",[dict(cohort=l,gjp_mode=k,other_mode=m,file=f,gjp=a,other=b)
                                            for l,k,m,f,a,b in details])
    if (out/"matched-wall-times.png").is_file():
        note.extend(["","![Repeated same-core wall-time ratios for EFP and Deep against GJP](matched-wall-times.png)","",
            "Each point is the ratio of per-file median process wall times across three runs on the same core. A value above 1× favors GJP. The EFP panel uses every shared solve. The Deep panel uses its fast repeat cohort.",""])
    if (data/"alt-deep-extra-5s-1g/report.md").is_file():
        note.extend(["","In the remaining 83 original files, a separate 5 s / 1 GiB comparison validated 82 GJP solutions with each policy, 67 Deep BFS solutions and 60 Deep greedy solutions. GJP had lower process wall time on every jointly verified file and policy. The same-core median per-file ratios were 11.24× for BFS and 7.08× for greedy. [Bounded Deep comparison](../alt-deep-extra-5s-1g/paired-gjp.md).",""])
    note.extend(["","## GJP and EFP wall seconds by domain","",
        "Each pair of medians uses only the files with a validated solution from both implementations under that policy. Bold marks the lower median. Rich Coin is listed separately. CC combines both source collections.","",
        "| Directory | BFS shared | GJP BFS | EFP BFS | Greedy shared | GJP greedy | EFP greedy |",
        "|---|---:|---:|---:|---:|---:|---:|"])
    for family in sorted({r["family"] for r in results}):
        cells=[family]
        for method in ("bfs","greedy"):
            times=[]
            for r in results:
                if r["family"]!=family: continue
                a,b=r["runs"].get("GJP "+method),r["runs"].get("EFP "+method)
                if a and b and a["result"]==b["result"]=="valid": times.append((a["wall_s"],b["wall_s"]))
            cells.append(str(len(times)))
            if times:
                a,b=(median(v) for v in zip(*times))
                cells.extend([f"**{a:.5f}**" if a<b else f"{a:.5f}",f"**{b:.5f}**" if b<a else f"{b:.5f}"])
            else:
                cells.extend(["—","—"])
        note.append("| "+" | ".join(cells)+" |")
    lengths=[]
    for r in results:
        ours=r["runs"].get("GJP bfs")
        for planner in ("EFP bfs","Deep bfs"):
            other=r["runs"].get(planner)
            if ours and other and ours["result"]==other["result"]=="valid":
                lengths.append(dict(file=r["file"],planner=planner,gjp=ours["length"],other=other["length"]))
    diffs=[x for x in lengths if x["gjp"]!=x["other"]]
    write_json(out/"bfs-lengths.json",lengths)
    note.extend(["","## Plan lengths","",
        f"The two BFS implementations returned equal plan lengths on {len(lengths)-len(diffs)} of {len(lengths)} paired planner/file comparisons. [BFS length checks](bfs-lengths.json) retain the individual measurements.",""])
    ours=[(r["runs"]["GJP bfs"],r["runs"]["GJP greedy"]) for r in results
          if all(r["runs"].get("GJP "+m,{}).get("result")=="valid" for m in ("bfs","greedy"))]
    if ours:
        shorter=sum(g["length"]>b["length"] for b,g in ours)
        equal=sum(g["length"]==b["length"] for b,g in ours)
        note.extend([f"Across {len(ours)} files solved by both GJP policies, the two policies returned equal plan length on {equal}. BFS returned a shorter plan on {shorter}.",""])
    assembly=next((r for r in results if r["file"].endswith("Assemble_B10__pl_5.txt")),None)
    if assembly and all("EFP "+m in assembly["runs"] for m in ("bfs","greedy")):
        b,g=(assembly["runs"]["EFP "+m] for m in ("bfs","greedy"))
        note.extend(["","In Assembly B10 the assembly action tests two 12-level nested beliefs. "
            f"Stock EFP BFS finished with status *{b['result']}* after {b['wall_s']:.1f} s and greedy finished "
            f"with status *{g['result']}* after {g['wall_s']:.1f} s. Both GJP policies found a five-action plan in under 4 ms. "
            "The EFP workers each used less than 6 MiB of resident memory after 15 minutes. "
            "[Original Assembly B10 problem](../efp-source/Assemble/Assemble_B10/Assemble_B10__pl_5.txt).",""])
    note.extend(communication_comparison(data))
    disagreements=[(r["file"],m,ev) for r in results for m,ev in r["runs"].items()
                   if "invalid" in ev["replay"].values()]
    if disagreements:
        note.extend(["","## Returned plans rejected by a validator","",
            "A failure in EFP's default representation can coexist with agreement between both native planners and EFP's alternative representation. The table retains the original replay outcomes and how the coverage table counts each plan.","",
            "| Original input | Search | Length | GJP replay | EFP POSS | EFP KRIPKE_OPT | Counted valid |",
            "|---|---|---:|---|---|---|---|"])
        for file,method,ev in disagreements:
            path=ev["path"]
            note.append(f'| [{file}](../{path}) | {method} | {ev["length"]} | {ev["replay"].get("cpp","—")} | {ev["replay"].get("efp","—")} | {ev["replay"].get("efp_kripke_opt","—")} | {ev["result"]=="valid"} |')
        if any(ev.get("adjudication") for _,_,ev in disagreements):
            note.extend(["","Several Deep Rich Coin plans pass native Deep, GJP and stock EFP's optimized Kripke replay. The default EFP possibility evaluator disagrees on a nested ignorance goal in Rich Coin pl_18. [Adjudication records with exact plans](../alt-3600s-16g/adjudication.json) and [shortened diagnostic trace](../alt-rich-replay/results.json)."])
        if any(f.endswith("SC_8_10__pl_12.txt") and m=="EFP greedy" for f,m,_ in disagreements):
            note.extend(["","On SC_Multi/SC_8_10/pl_12, e and h jointly hear q near the start of EFP's 130-action plan. Stock EFP reverses e's belief about h at step 100 during a public move. Its reported plans for pl_8 and pl_9 are the same 100-action prefix. Instrumentation traced a merge of distinct worlds to the 16-bit repetition field wrapping. Widening that field in a separate diagnostic build removes the merge. GJP, Deep, and EFP's own KRIPKE_OPT representation reject the disputed plans. The measured EFP executable is the stock build. [Cross-checks and diagnostic traces](../all-domain-3600s-16g/sc-long-trace/report.md)."])
    fb_paths=sorted((data/"efp-fb-pilot/records").glob("*--greedy.json"))
    if fb_paths:
        fb=Counter()
        for path in fb_paths:
            r=read(path)
            fb[decision(r["search"],r["replay"])]+=1
        note.extend(["","## Bisimulation sensitivity","",
            f"Stock EFP greedy with fast bisimulation completed {len(fb_paths)} primary files in a 4 s / 1 GiB pilot. The pilot recorded "+", ".join(f"{v} {k}" for k,v in sorted(fb.items()))+". In the pinned EFP source the BFS function resets the bisimulation switch before search. A BFS invocation with this switch gives the same algorithm. [Per-file records](../efp-fb-pilot/records/).",""])
    alt_efp=sorted((data/"efp-kopt-8s-1g/records").glob("*.json"))
    if alt_efp:
        note.extend(["","## EFP representation sensitivity","",
            "This additional pilot runs stock EFP with KRIPKE_OPT on the original group files at 8 s / 1 GiB. Acceptance requires agreement with GJP and replay using that same original EFP Kripke representation. The default possibility-based replay is retained in each record. [Pilot logs and configurations](../efp-kopt-8s-1g/records/).","",
            "| Search | Completed | Valid | Memory | Timeout | Other |","|---|---:|---:|---:|---:|---:|"])
        for mode in ("bfs","greedy"):
            counts=Counter()
            for path in alt_efp:
                row=read(path)
                if row["method"]!=mode: continue
                s=row["search"]["status"]
                if s=="solved" and all(row["replay"].get(k,{}).get("status")=="valid" for k in ("cpp","KRIPKE_OPT")):
                    s="valid"
                counts[s]+=1
            note.append("| "+" | ".join(map(str,[mode,sum(counts.values()),counts["valid"],counts["memory"],
                        counts["timeout"],sum(v for k,v in counts.items() if k not in ("valid","memory","timeout"))]))+" |")
    note.extend(["","## Interpreting the measurements","",
        "The frozen full-history solver solved the same 27 files with BFS and the same 28 with greedy at 60 s / 8 GiB and 3,600 s / 16 GiB. At the larger limit all remaining failures exhausted memory. The static Coin adapter derives the belief information required by the guards and goals from the input. Histories that agree on the physical state and on this information can share a visited entry. In Rich Coin pl_21, full-history BFS generated 67,108,864 nodes and reached the memory limit. The new representation generated 20,616 nodes, pruned 112,190 candidate duplicates, and found a 21-action plan in 0.069 s. Both modes use a visited bitmap. [Per-input duplicate-checking comparison](../gjp-native-3600s-16g/ABLATION.md).","",
        "EFP's subgoal heuristic sometimes expands fewer nodes. In the original Coin pl_5 greedy run it expanded 9 nodes to find a 7-action plan. GJP expanded 47 nodes to find a 5-action plan. Median matched wall times were 10.56 ms for EFP and 5.98 ms for GJP. Their internal search timers reported 2.29 ms and 0.15 ms, respectively. [Repeated case measurements](../gjp-efp-paired-all-shared/case-medians.json).","",
        "In SC_Multi/SC_10_8/pl_9 the goal is B(b,B(g,q)). Only a senses q. Agent b hears announcements at locations 1, 2 and 3, while g hears them at 6, 7 and 8. From any plan, remove the announcements that g hears. Agent b sees the same actions. The remaining plan stays executable because only a announces, movement depends only on location, and deleting those announcements cannot undo a's private sensing. In this indistinguishable history g never learns q. Both GJP policies exhaust the finite search after 273 expansions. Stock EFP and GJP both reject the published header plan ending in shout_8. [Original input](../efp-source/SC_Multi/SC_10_8/SC_10_8__pl_9.txt) and [header replays](../communication-headers/inventory.json).","",
        "The large runs use Release GJP and the pinned g++ -O1 EFP build with its launcher. Deep runs directly. Millisecond differences can depend on process startup, compiler flags, cache state and contention. The [matched EFP timing report](../gjp-efp-paired-all-shared/REPORT.md) covers every jointly solved file in the 32-file cohort with three measurements per planner, matching CPU, compiler optimization and launcher. The [native Deep timing control](../gjp-deep-paired/REPORT.md) repeats the fast cases on one CPU. A [second Deep control](../alt-3600s-16g/paired-cpu8.md) includes all 47 shared file/policy pairs on Deep's core. [Cases where another process finished sooner](slower-instances.json) include the underlying records.","",
        "Stock PLATO returned a one-action Assembly plan that failed both validators. Its initial model had 16 worlds and 512 individual accessibility edges. The common-goal evaluator received zero group-reachability edges and incorrectly accepted the qualifications for assembly. The common-goal results above are diagnostic. [Stock diagnostic](../alt-plato-diagnosis/stock.json).","",
        "The input adapters exploit restrictions such as static communicated facts and public evidence. The demonstrated speedups apply to these implementations on the archived EFP and Deep files. The IEPC competition uses a separate benchmark suite.",""])
    (out/"report.md").write_text("\n".join(note))


if __name__=="__main__":
    main()
