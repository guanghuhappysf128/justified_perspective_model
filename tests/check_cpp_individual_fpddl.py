"""Compare individual search through direct FPDDL and the original JSON input."""

import argparse
import json
import logging
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from export_jpm_ir import export_ir
from instance_runner import load_problem
from search_algorithms.bfsdc import bfsdc


def run(binary, args):
    p = subprocess.run([binary, *args], capture_output=True, text=True, timeout=60)
    if p.returncode not in (0, 1):
        raise AssertionError(f"{' '.join(map(str, args))}\n{p.stdout}\n{p.stderr}")
    result = json.loads(p.stdout)
    result.pop("search_time", None)
    return result


def reference_replay(solver, problem, module, plan, goals, valid):
    folder = problem.parent
    before, original_goals = problem.read_text().split("(:goal", 1)
    _, after = original_goals.split("(:ranges", 1)
    with tempfile.TemporaryDirectory() as directory:
        fixture = Path(directory) / "problem.pddl"
        fixture.write_text(f"{before}(:goal (and {goals}))\n(:ranges{after}")
        handlers = [logging.NullHandler()]
        model = load_problem(str(folder / "domain.pddl"), str(fixture), str(folder / module), handlers)
        oracle = bfsdc(handlers, "bfsdc").validating(plan, model, 30, 1)
        got = run(solver, ["--domain", folder / "domain.pddl", "--problem", fixture, "--replay", *plan])
        assert oracle["valid"] is valid and got["valid"] is valid, (problem, oracle, got)
        assert sorted(got["goal_results"]) == sorted(oracle.get("goal_results", {}).values()), (problem, oracle, got)


def check_observers(solver):
    # A last called B before B called C. The observed B history must be truncated.
    calls = ["calling_a_b", "calling_b_c"]
    gossip_goals = """
        (= (@jp ("b [a]") (called b)) '0-a')
        (= (called b) '0-a-c')
        (= (@ep ("+ b [a]") (= (secret c) 3)) ep.unknown)
        (= (@ep ("+ b [b]") (= (secret c) 3)) ep.true)
    """
    for path in ("benchmarks/gossip4/problem_01.pddl", "converted_from_epddl/gossip/gos_1_from_epddl.pddl"):
        reference_replay(solver, ROOT / path, "gossip.py", calls, gossip_goals, True)

    trick = ["magician_turn_the_top_card_back m c", "audience_shuffling_card a c",
             "audience_finished_shuffling_and_checking_the_top_card a c", "magician_secretly_peeking m c",
             "magician_finish_peeking m c", "surprise_by_reveal_known_the_value m a c"]
    for level in (1, 2):
        p = ROOT / "heterogeneous_benchmarks/magic" / f"problem0{level}_audience_level{level}.pddl"
        reference_replay(solver, p, "magic.py", trick, "(= (surprised a) 1)", level == 2)
        reference_replay(solver, p, "magic.py", trick[:1],
                         """(= (@ep ("+ b [a] + b [m]") (= (number c) '1')) ep.true)""", level == 2)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path)
    parser.add_argument("--all", action="store_true", help="Exercise all stock instances with registered observers")
    parser.add_argument("--max-expanded", type=int, default=1)
    args = parser.parse_args()
    solver = args.solver.resolve(strict=True)
    count = 0
    search = ["--search", "bfsdc", "--max-expanded", str(args.max_expanded)]
    with tempfile.TemporaryDirectory() as directory:
        ir = Path(directory) / "reference.json"
        for suite in ("benchmarks", "converted_from_epddl", "heterogeneous_benchmarks"):
            for config in sorted((ROOT / suite).glob("*/visibility.json")):
                folder = config.parent
                domain = folder / "domain.pddl"
                problems = sorted(p for p in folder.glob("*.pddl") if p != domain)
                for problem in problems if args.all else problems[:1]:
                    ir.write_text(json.dumps(export_ir(domain, problem)))
                    original = ["--task", ir]
                    direct = ["--domain", domain, "--problem", problem]
                    expected = run(solver, [*original, *search])
                    got = run(solver, [*direct, *search])
                    assert got == expected, (problem, got, expected)
                    replay = ["--replay", *got["plan"]]
                    native_result = run(solver, [*direct, *replay])
                    reference = run(solver, [*original, *replay])
                    assert native_result == reference, (problem, native_result, reference)
                    count += 1
    print(f"Matched JSON-input search and replay for {count} individual FPDDL tasks "
          f"(expansion limit {args.max_expanded}).")
    check_observers(solver)
    print("Matched six independent Python replays for computed Gossip observations and bounded Magic.")
