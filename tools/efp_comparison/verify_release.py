"""Check that the current default C++ executable reproduces the frozen GJP outcomes."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from all_domains import inventory
from compare import DEFAULT_DATA, digest, write_json


def read(path):
    return json.loads(path.read_text())


def archived(path, case, method):
    record=read(path)
    if "search" in record:
        return record["search"]
    return next(r for r in record["records"] if r["sha256"]==case["sha256"])[method]["cpp"]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--binary",type=Path,default=Path("cpp/build/jpm_cpp_solver"))
    p.add_argument("--data",type=Path,default=DEFAULT_DATA)
    p.add_argument("--cpu",type=int,default=0)
    args=p.parse_args()
    os.sched_setaffinity(0,{args.cpu})
    binary,data=args.binary.resolve(),args.data.resolve()
    out=data/"planner-comparison"
    rows=read(out/"instances.json")
    primary,extra=inventory(data)
    cases={c["sha256"]:c for c in primary+extra}
    evidence=[]
    for row in rows:
        case=cases[row["sha256"]]
        for method,algorithm in (("bfs","bfsdc"),("greedy","greedy")):
            run=row["runs"].get("GJP "+method)
            if not run:
                continue
            expected=archived(data/run["path"],case,method)
            command=[str(binary),"--efp",case["source"],"--search",algorithm,
                     "--timeout","30","--memory-mib","1024"]
            fresh=json.loads(subprocess.check_output(command,timeout=35))
            match=all(fresh.get(k)==expected.get(k) for k in ("running","plan","expanded"))
            evidence.append(dict(file=row["file"],sha256=case["sha256"],method=method,match=match,
                                 outcome=fresh["running"],length=len(fresh["plan"]),expanded=fresh["expanded"]))
    write_json(out/"release-check.json",dict(binary_sha256=digest(binary),cases=len(cases),
               verified=sum(r["match"] for r in evidence),runs=evidence))
    mismatched=[r for r in evidence if not r["match"]]
    if mismatched:
        raise ValueError(mismatched)
    if len(evidence)!=2*len(cases):
        raise ValueError(f"Waiting for {2*len(cases)-len(evidence)} frozen searches")
    print(f"{len(evidence)} default C++ searches reproduced frozen status, plan and expansion count.")


if __name__=="__main__":
    main()
