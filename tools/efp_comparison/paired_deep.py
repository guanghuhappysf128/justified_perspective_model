"""Run native Release GJP and Deep with interleaving on their jointly validated fast cases."""
import argparse
from collections import defaultdict
import fcntl
import json
import os
from pathlib import Path
from statistics import median

import alternates
from compare import digest, write_json
from extended_native import archived_validations
from long_efp import run_limited, validate
from paired_native import certified, read
from paired_control import memory_stats


def report(out, selected):
    rows = []
    for name in selected:
        samples = [read(out/"records"/f"{name}--r{i}.json") for i in range(1,4)]
        first = samples[0]
        row = dict(key=name, file=first["file"], suite=first["suite"], policy=first["policy"],
                   domain=first["file"].split("/")[0])
        for s in ("gjp","deep"):
            row[s] = dict(wall=median(x[s]["wall_s"] for x in samples),
                          expanded=median(x[s]["expanded"] for x in samples),
                          length=median(len(x[s]["plan"]) for x in samples))
        row["ratio"] = row["deep"]["wall"] / row["gjp"]["wall"]
        row["swap_samples"] = sum(x["before"]!=x["after"] for x in samples)
        rows.append(row)
    write_json(out/"case-medians.json", rows)
    lines = ["# Native Release GJP versus Deep", "",
        "Each solver ran three times per matched file and search policy on logical CPU 14. Both ran "
        "natively, through the same resource-limit wrapper and watchdog. Each process had 3600 seconds "
        "wall and 16 GiB address space. Every eligible Deep primary search took at most two seconds and "
        "both planners had validated plans. For each file, each solver contributes its median of three "
        "wall times. The ratio column is the median of the paired Deep/GJP ratios. Replay is excluded.", "",
        "| Domain | Policy | Pairs | GJP faster | Deep faster | GJP wall (ms) | Deep wall (ms) | Deep/GJP |",
        "|---|---|---:|---:|---:|---:|---:|---:|"]
    by = defaultdict(list)
    for r in rows:
        by[r["domain"],r["policy"]].append(r)
        by["All",r["policy"]].append(r)
    for (domain,mode),group in sorted(by.items(),key=lambda x:(x[0][0]=="All",x[0])):
        wins = sum(r["ratio"]>1 for r in group)
        losses = sum(r["ratio"]<1 for r in group)
        lines.append(f"| {domain} | {mode} | {len(group)} | {wins} | {losses} | "
                     f"{1000*median(r['gjp']['wall'] for r in group):.3f} | "
                     f"{1000*median(r['deep']['wall'] for r in group):.3f} | "
                     f"{median(r['ratio'] for r in group):.2f}× |")
    lines += ["", "## Cases where Deep was faster", ""]
    losses = sorted((r for r in rows if r['ratio']<1),key=lambda r:r["ratio"])
    for r in losses:
        g,d = r["gjp"],r["deep"]
        lines.append(f"- {r['suite']}/{r['file']} ({r['policy']}), {1000*g['wall']:.3f} ms GJP "
                     f"versus {1000*d['wall']:.3f} ms Deep. Expanded {g['expanded']} versus "
                     f"{d['expanded']}. Plan lengths {g['length']} versus {d['length']}.")
    if not losses:
        lines.append("GJP had lower median wall time in every included comparison.")
    lines += ["",f"System swap counters changed during {sum(r['swap_samples'] for r in rows)} of {3*len(rows)} paired repetitions."]
    (out/"REPORT.md").write_text("\n".join(lines)+"\n")


def run(args):
    data,out=args.data.resolve(),args.output.resolve()
    os.sched_setaffinity(0,{args.cpu})
    gp, dp = data/"gjp-coin-summary-3600s-16g", data/"alt-3600s-16g"
    gb, db = gp/"jpm_cpp_solver",data/"alternate-runtime/deep-build/bin/deep"
    meta = dict(cpu=args.cpu, seconds=3600, gib=16, cutoff=2, gjp=digest(gb), deep=digest(db),
                harness=digest(Path(__file__)), repeats=3)
    if meta["gjp"]!=read(gp/"metadata.json")["binary_sha256"] or meta["deep"]!=read(dp/"metadata.json")["deep_sha256"]:
        raise ValueError("Primary binary changed")
    if (out/"metadata.json").exists() and read(out/"metadata.json")!=meta:
        raise ValueError("Run configuration changed")
    write_json(out/"metadata.json",meta)
    selected,excluded={},{}
    for p in sorted((gp/"records").glob("*.json")):
        g=read(p)
        mode="bfs" if g["algorithm"]=="bfsdc" else "greedy"
        prefix=p.stem.rsplit("--",1)[0]
        name=prefix+"--"+mode
        deepfile=dp/"records"/f"{prefix}--deep-{mode}.json"
        if not deepfile.exists():
            excluded[name]="awaiting primary Deep record"
            continue
        d=read(deepfile)
        if not certified(g) or not certified(d) or d["search"]["wall_s"]>2:
            excluded[name]=dict(gjp=g["search"]["status"],deep=d["search"]["status"],deep_wall=d["search"]["wall_s"],
                                deep_replay={k:v["status"] for k,v in d["replay"].items()})
            continue
        if d["sha256"]!=g["sha256"] or digest(Path(g["source"]))!=g["sha256"]:
            raise ValueError("Source changed: "+name)
        selected[name]=(g,d,mode)
    write_json(out/"cohort.json",dict(eligible=list(selected),excluded=excluded))
    plans=archived_validations(data)
    items=list(selected.items())
    for trial in range(3):
        offset=len(items)*trial//3
        for idx,(name,(g,d,mode)) in enumerate(items[offset:]+items[:offset]):
            file=out/"records"/f"{name}--r{trial+1}.json"
            if file.exists():
                continue
            order=["gjp","deep"] if (idx+offset+trial)%2==0 else ["deep","gjp"]
            r=dict(key=name,file=g["file"],suite=g["suite"],policy=mode,trial=trial+1,order=order,
                   sha256=g["sha256"],before=memory_stats())
            for s in order:
                stage=f"{name}--r{trial+1}--{s}"
                if s=="gjp":
                    cmd=[gb,"--efp",g["source"],"--search",g["algorithm"],"--coin-summary",
                         "--timeout","3600","--memory-mib","16384"]
                    rec,txt=run_limited(cmd,out/"logs"/(stage+".search.log"),3600,16)
                    if rec["exit_code"] or "status" in rec: raise ValueError(str(rec))
                    rec.update(json.loads(txt))
                    rec["status"]="solved" if rec["running"]=="SUCC" else "error"
                else:
                    rec=alternates.search("deep-"+mode,d,data,out,stage,3600,16)
                if rec["status"]!="solved": raise ValueError(str(rec))
                primary=g if s=="gjp" else d
                if rec["plan"]==primary["search"]["plan"]:
                    rec["cross_validation"]="identical to dual-validated primary plan"
                else:
                    checks={}
                    for checker in ("cpp","efp"):
                        prior=plans.get((g["sha256"],tuple(rec["plan"]))) if checker=="efp" else None
                        if prior:
                            checks[checker]=dict(status="valid",exact_plan_evidence=str(prior))
                        else:
                            checks[checker]=validate(g,checker,rec["plan"],data/"efp-runtime/run-efp",
                                data/"gjp-native-3600s-16g/jpm_cpp_solver",out/"logs"/f"{stage}.{checker}.log",3600,16)
                    if any(v["status"]!="valid" for v in checks.values()):
                        raise ValueError(f"Different repeated plan failed validation: {stage}")
                    rec["cross_validation"]=checks
                r[s]=rec
            r["after"]=memory_stats()
            write_json(file,r)
    report(out,selected)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("output",type=Path)
    p.add_argument("--data",type=Path,default=Path("../results"))
    p.add_argument("--cpu",type=int,default=14)
    args=p.parse_args()
    for folder in ("records","logs"):
        (args.output/folder).mkdir(parents=True,exist_ok=True)
    with (args.output/"run.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run(args)
