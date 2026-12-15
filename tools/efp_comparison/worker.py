"""Run one GJP search or independent replay on the supplied original EFP input."""

import argparse
import importlib
import json
import logging
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "jp")]
from search_algorithms.bfsdc import bfsdc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain", choices=("cc", "coin", "assembly"))
    parser.add_argument("source", type=Path)
    parser.add_argument("seconds", type=int)
    parser.add_argument("gib", type=int)
    parser.add_argument("--replay", nargs="*")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    problem = importlib.import_module(f"tools.efp_comparison.{args.domain}").load(args.source)
    search = bfsdc([], "bfsdc")
    limits = (args.seconds, args.gib)
    if args.replay is None:
        result = search.searching(problem, *limits)
    else:
        result = search.validating(args.replay, problem, *limits)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
