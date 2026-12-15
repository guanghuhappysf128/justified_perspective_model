"""Cross-check the native FPDDL entry point against the archived group plans."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_group_benchmarks import HANDLERS, TABLE_WITNESSES, load_cases
from instance_runner import load_problem
from search_algorithms.bfsdc import bfsdc


def native(solver, domain, problem, plan):
    run = subprocess.run(
        [solver, "--domain", domain, "--problem", problem, "--replay", *plan],
        capture_output=True, text=True, timeout=30,
    )
    if run.returncode:
        raise RuntimeError(f"{problem.name}: {run.stdout}\n{run.stderr}")
    return json.loads(run.stdout)


def reference(folder, problem, plan):
    model = load_problem(str(folder / "domain.pddl"), str(problem),
                         str(folder / f"{folder.name}.py"), HANDLERS)
    return bfsdc(HANDLERS, "bfsdc").validating(plan, model, 30, 1)


def check_registered_observers(solver):
    coin = ROOT / "benchmarks/coin"
    grapevine = ROOT / "benchmarks/grapevine"
    checks = 0
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        problem = tmp / "problem.pddl"

        def goal_in(original, goal):
            before, end = original.read_text().split("(:goal", 1)
            _, after = end.split("(:ranges", 1)
            return f"{before}(:goal (and {goal}))\n(:ranges{after}"

        def compare(folder, actions):
            result = native(solver, folder / "domain.pddl", problem, actions)
            oracle = reference(folder, problem, actions)
            assert result["duplicate_key"] == "history", result
            assert result["goal_values"] == list(oracle["goal_values"].values()), (actions, result, oracle)
            assert result["valid"] == oracle["valid"], (actions, result, oracle)

        coin_problem = coin / "problem_01.pddl"
        # The local enum order differs between coin and peeking. Turning the
        # coin rotates its declared enum, including when the observer misses it.
        for op in ["eb", "db", "cb"]:
            goal = f'(= (@ep ("+ {op} [a,b]") (= (coin c) \'tail\')) ep.true)'
            problem.write_text(goal_in(coin_problem, goal))
            for plan in [[], ["turn_coin c", "peek a"],
                         ["turn_coin c", "peek a", "return a", "peek b"]]:
                compare(coin, plan)
                checks += 1
        # Stock Grapevine visibility compares two different local integer
        # ranges and enum-valued secrets, including on projected states.
        graph = grapevine / "problem01_4ag_2g_1d.pddl"
        problem.write_text(goal_in(graph, '(= (@ep ("+ b [a] + db [a,b]") (= (shared_value as) \'f\')) ep.true)'))
        for plan in [[], ["lying_own_secret a as"], ["lying_own_secret a as", "quiet as"]]:
            compare(grapevine, plan)
            checks += 1
        # The only group query can occur in an action guard. Place the observer
        # metadata alongside the adapted domain just as a user would.
        adapted = tmp / "coin"
        adapted.mkdir()
        shutil.copy(coin / "visibility.json", adapted)
        shutil.copy(coin / "coin.py", adapted)
        original = (coin / "domain.pddl").read_text()
        (adapted / "domain.pddl").write_text(original.replace(
            "(= (peeking a) 'f')", '(= (@ep ("+ cb [a,b]") (= (peeking a) \'f\')) ep.true)'))
        problem.write_text(coin_problem.read_text())
        compare(adapted, ["peek a"])
        checks += 1

        # Computed observers return derived values, which cannot be pooled by
        # selecting the visible coordinates of the original state.
        gossip = ROOT / "benchmarks/gossip4"
        problem.write_text(goal_in(gossip / "problem_01.pddl", goal))
        proc = subprocess.run([solver, "-d", gossip / "domain.pddl", "-p", problem, "--replay"],
                              capture_output=True, text=True)
        assert proc.returncode and "computed observer" in json.loads(proc.stdout)["reason"], proc.stdout
        bounded = goal_in(coin_problem, goal).replace("(:ranges", "(:nesting a)\n(:ranges")
        problem.write_text(bounded)
        proc = subprocess.run([solver, "-d", coin / "domain.pddl", "-p", problem, "--replay"],
                              capture_output=True, text=True)
        assert proc.returncode and "bounded" in json.loads(proc.stdout)["reason"], proc.stdout
    return checks + 2


def check_archives(solver):
    checks = 0
    for label, (folder, source) in load_cases().items():
        problem = folder / f"problem_{label.lower()}.pddl"
        plan = [step.replace("-", " ") for step in source["plan"]]
        trials = [(plan, label not in TABLE_WITNESSES)]
        if label in TABLE_WITNESSES:
            trials.append((TABLE_WITNESSES[label], True))
        for actions, valid in trials:
            result = native(solver, folder / "domain.pddl", problem, actions)
            oracle = reference(folder, problem, actions)
            expected_values = list(oracle["goal_values"].values())
            expected_goals = list(oracle["goal_results"].values())
            assert oracle["valid"] is valid, (label, oracle)
            assert result["valid"] is valid, (label, result)
            assert result["goal_values"] == expected_values, (label, result, oracle)
            assert result["goal_results"] == expected_goals, (label, result, oracle)
            checks += 1
    return checks


def check_relay(solver):
    folder = ROOT / "benchmarks/grapevine"
    original = (folder / "problem01_4ag_2g_1d.pddl").read_text()
    before, end = original.split("(:goal", 1)
    _, after = end.split("(:ranges", 1)
    lie = "lying_own_secret a as"
    quiet = "quiet as"
    relay = "sharing_others_secret b as"
    # After quiet, b still remembers the lie while the real shared_value is t.
    # The scalar query reads the RHS in the real state. The signed atom reads
    # both operands in b's perspective. The relay then broadcasts b's prior f.
    trials = [
        ([], '(= (@jp ("b [b]") (shared_value as)) jp.none)', True),
        ([relay], "(= (shared_value as) 'f')", False),
        ([lie, quiet], '(!= (@jp ("b [b]") (shared_value as)) (shared_value as))\n'
         '(= (@ep ("+ b [b]") (= (shared_value as) (shared_value as))) ep.true)', True),
        ([lie, quiet, relay], "(= (shared_value as) 'f')", True),
    ]
    with tempfile.TemporaryDirectory() as directory:
        problem = Path(directory) / "problem.pddl"
        for plan, goal, valid in trials:
            problem.write_text(f"{before}(:goal (and {goal}))\n(:ranges{after}")
            oracle = reference(folder, problem, plan)
            result = native(solver, folder / "domain.pddl", problem, plan)
            assert oracle["valid"] is valid, (plan, oracle)
            assert result["valid"] is valid, (plan, result)
    return len(trials)


def check_search(solver, baseline):
    references = {r["case"]: r["search"]["path_length"] for r in json.loads(baseline.read_text())
                  if r["search"]["running"] == "SUCC" and r["search_replay"]["valid"]}
    cases = load_cases()
    if references.keys() != cases.keys():
        raise ValueError("expected a validated reference length for every paper case")
    for label, (folder, _) in cases.items():
        domain = folder / "domain.pddl"
        problem = folder / f"problem_{label.lower()}.pddl"
        result = subprocess.run([solver, "-d", domain, "-p", problem, "-s", "bfsdc", "--timeout", "60"],
                                check=True, capture_output=True, text=True, timeout=65)
        search = json.loads(result.stdout)
        assert search["running"] == "SUCC" and len(search["plan"]) == references[label], (label, search)
        assert native(solver, domain, problem, search["plan"])["valid"], (label, search)
        assert reference(folder, problem, search["plan"])["valid"], (label, search)
    return len(cases)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("solver", type=Path, help="Built jpm_cpp_solver executable")
    parser.add_argument("--search-reference", type=Path, help="Check BFSdc lengths against a group-bfsdc.json archive")
    args = parser.parse_args()
    solver = args.solver.resolve(strict=True)
    print(f"Passed {check_archives(solver)} paper replays and {check_relay(solver)} scalar JP checks.")
    print(f"Passed {check_registered_observers(solver)} adapted-domain group checks.")
    if args.search_reference:
        print(f"Matched reference length and both replays on {check_search(solver, args.search_reference)} searches.")
