#!/usr/bin/env python3
"""Time uncached single queries on prefixes of one synthetic Number trace."""

import argparse
import json
from pathlib import Path
import platform
import statistics
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jp"))

from epistemic_model import EpistemicModel
from group_belief import GroupEvaluation
from util import Condition, ConditionOperatorType, Ternary, parse_ep_query


AGENTS = ("a", "b", "c", "d")
LENGTHS = (12, 24, 48)
SIZES = (1, 2, 4)


class Observer:
    def checkVisibility(self, state, agent, var, *_):
        return var == "viewer" or state["viewer"] == agent


def trace():
    # A public viewer and a private number. Peek, return, then change n by
    # one, reversing direction at 0 and 4. Keep four agents in every trace.
    n, direction = 0, 1
    states = [dict(viewer="", n=n)]
    for i in range(max(LENGTHS) // 3):
        states.append(dict(viewer=AGENTS[i % len(AGENTS)], n=n))
        states.append(dict(viewer="", n=n))
        n += direction
        if n in (0, 4):
            direction *= -1
        states.append(dict(viewer="", n=n))
    return states


def measure(history, members, op, repeats):
    model = EpistemicModel([], {}, {}, {}, {}, Observer())
    test = Condition()
    test.condition_variable = "n"
    test.condition_operator = ConditionOperatorType.LESS
    test.target_value = 5
    query = parse_ep_query(f"+ {op} [{','.join(members)}]")
    samples = []
    for trial in range(repeats + 1):
        # New history and fixed-point caches for every evaluation.
        started = time.perf_counter_ns()
        result = GroupEvaluation(model, history).evaluate(query, test)
        elapsed_ms = (time.perf_counter_ns() - started) / 1_000_000
        if result != Ternary.TRUE:
            raise AssertionError((op, members, len(history), result))
        if trial:  # exclude one warm-up
            samples.append(elapsed_ms)
    return dict(
        operator=op, members=members, steps=len(history) - 1, states=len(history),
        samples_ms=samples, median_ms=statistics.median(samples),
        common_rounds=model.common_stats["rounds_max"],
        common_size=model.common_stats["size_max"],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=21)
    parser.add_argument("--json-out", type=Path)
    args = parser.parse_args()
    if args.repeats <= 0:
        parser.error("--repeats must be positive")
    states = trace()
    rows = []
    print("query  agents  steps    median_ms  rounds  histories")
    for op in ("eb", "db", "cb"):
        for size in SIZES:
            for length in LENGTHS:
                row = measure(states[:length + 1], AGENTS[:size], op, args.repeats)
                rows.append(row)
                print(f"{op:5} {size:7} {length:6} {row['median_ms']:12.4f} "
                      f"{row['common_rounds']:7} {row['common_size']:10}")
    if args.json_out:
        report = dict(python=platform.python_version(), system=platform.platform(),
                      repeats=args.repeats, population=AGENTS, history=states, rows=rows)
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
