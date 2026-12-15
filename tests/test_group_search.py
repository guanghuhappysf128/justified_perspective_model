import json
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "jp"))

from instance_runner import load_problem
from search_algorithms.bfs import bfs
from search_algorithms.bfsdc import bfsdc
from search_algorithms.bfsdcu import bfsdcu


DOMAIN = """(define
    (domain gate)
    (:types
        agent)
    (:functions (phase) (secret))
    (:action reveal
        :parameters ()
        :precondition ((= (phase) 0))
        :effect ((assign (phase) 1)))
    (:action hide
        :parameters ()
        :precondition ((= (phase) 1))
        :effect ((assign (phase) 0)))
    (:action open
        :parameters ()
        :precondition ((= (phase) 0))
        :effect ((assign (phase) 2)))
    (:action finish
        :parameters (?i - agent)
        :precondition ((= (phase) 2) (= (@ep ("+ eb [a,b]") (= (secret) 1)) ep.true))
        :effect ((assign (phase) 3)))
)
"""

PROBLEM = """(define
    (problem gate1)
    (:domain gate)
    (:agents
        a b - agent)
    (:objects)
    (:init (assign (phase) 0) (assign (secret) 1))
    (:goal (and {goal}))
    (:ranges (phase integer [0,3]) (secret integer [0,1]))
    (:rules)
)
"""


class GateVisibility:
    def checkVisibility(self, state, agent, variable, *args):
        if variable == "secret":
            return state["phase"] == 1
        return agent == "a"


class GroupSearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.domain = self.folder / "domain.pddl"
        self.problem_path = self.folder / "problem.pddl"
        self.domain.write_text(DOMAIN)
        self.handlers = [logging.NullHandler()]

    def problem(self, goal="(= (phase) 3)"):
        self.problem_path.write_text(PROBLEM.format(goal=goal))
        return load_problem(self.domain, self.problem_path, GateVisibility(), self.handlers)

    def test_later_group_precondition_requires_a_revisited_world(self):
        # Reveal and hide restore the exact initial world. The group query
        # becomes relevant only after opening the gate.
        expected = ["reveal", "hide", "open", "finish a"]
        for solver in (bfs, bfsdc, bfsdcu):
            with self.subTest(solver=solver.__name__):
                search = solver(self.handlers, solver.__name__)
                problem = self.problem()
                self.assertTrue(problem.has_group_queries)
                result = search.searching(problem, 10, 1, max_depth=4)
                self.assertEqual(result["running"], "SUCC")
                self.assertEqual(result["plan"], expected)
                replay = search.validating(expected, self.problem(), 10, 1)
                self.assertTrue(replay["valid"])
                self.assertEqual(replay["plan"], expected)

    def test_unknown_group_goal_may_become_satisfied_later(self):
        # A sees phase, B never does. EB(phase=3) changes from FALSE to UNKNOWN.
        goal = '(= (@ep ("$ eb [a,b]") (= (phase) 3)) ep.true)'
        search = bfsdcu(self.handlers, "bfsdcu")
        result = search.searching(self.problem(goal), 10, 1, max_depth=4)
        self.assertEqual(result["running"], "SUCC")
        self.assertEqual(result["pruned_by_unknown"], 0)
        replay = search.validating(result["plan"], self.problem(goal), 10, 1)
        self.assertTrue(replay["valid"])
        self.assertEqual(list(replay["goal_values"].values()), ["TRUE"])

    def test_replay_requires_a_legal_suffix_and_final_goal(self):
        search = bfsdcu(self.handlers, "bfsdcu")
        problem = self.problem("(= (phase) 0)")
        self.assertTrue(search.validating([], problem, 10, 1)["valid"])
        self.assertTrue(search.validating(["reveal", "hide"] * 2, problem, 10, 1)["valid"])
        self.assertFalse(search.validating(["reveal"], problem, 10, 1)["valid"])
        result = search.validating(["reveal", "hide", "finish a"], problem, 10, 1)
        self.assertEqual(result["running"], "INVALID")
        self.assertEqual(result["failed_step"], 3)
        self.assertEqual(result["plan"], [])

    def test_individual_visited_check_does_not_mutate_histories(self):
        search = bfsdc(self.handlers, "bfsdc")
        history = [{"x": 0}, {"x": 1}]
        cache = {"f [a] ": history}
        self.assertTrue(search._duplication_check(history[-1], cache))
        self.assertIs(cache["f [a] "], history)
        self.assertFalse(search._duplication_check(history[-1], cache))

    def test_group_sibling_deduplication_precedes_evaluation(self):
        # Either agent can reveal the same secret. Both actions yield the
        # same history, so BFSdc needs only one successor goal evaluation.
        self.domain.write_text(DOMAIN.replace(":parameters ()", ":parameters (?i - agent)", 1))
        plain = bfs(self.handlers, "bfs").searching(self.problem(), 10, 1, max_depth=1)
        checked = bfsdc(self.handlers, "bfsdc").searching(self.problem(), 10, 1, max_depth=1)
        self.assertEqual(plain["pruned_by_visited"], 0)
        self.assertEqual(checked["pruned_by_visited"], 1)
        self.assertEqual(checked["goal_checked"], plain["goal_checked"] - 1)

    def test_bounded_outcomes_and_restoration_after_interrupted_evaluation(self):
        search = bfsdc(self.handlers, "bfsdc")
        problem = self.problem()
        self.assertEqual(search.searching(problem, 10, 1, max_depth=3)["running"], "DEPTH_LIMIT")
        self.assertEqual(search.searching(problem, 10, 0)["running"], "MEMORYOUT")
        model = problem.epistemic_model
        previous_check = model.check_limits

        def interrupt(*args):
            search.deadline = 0
            model.check_limits()

        with patch.object(problem, "is_goal", side_effect=interrupt):
            result = search.validating([], problem, 10, 1)
        self.assertEqual(result["running"], "TIMEOUT")
        self.assertIsNone(result["valid"])
        self.assertNotIn("goal_values", result)
        self.assertIs(model.check_limits, previous_check)
        self.assertIsNone(model.ep_results)

    def test_cli_explicit_empty_plan(self):
        source = ROOT / "benchmarks" / "bbl"
        problem = (source / "problem01.pddl").read_text().replace(
            '+ b [b]', '+ cb [a,b]'
        ).replace("ep.true", "ep.unknown")
        self.problem_path.write_text(problem)
        result = subprocess.run(
            [sys.executable, str(ROOT / "jp" / "instance_runner.py"),
             "-d", str(source / "domain.pddl"), "-p", str(self.problem_path),
             "-e", str(source / "bbl.py"), "-o", str(self.folder),
             "--plan_actions="],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        replay = json.loads(next(self.folder.glob("*_validation.json")).read_text())
        self.assertTrue(replay["valid"])
        self.assertEqual(replay["plan"], [])
        self.assertEqual(list(replay["goal_values"].values()), ["UNKNOWN"])
        self.assertGreater(replay["common_computations"], 0)
        self.assertGreater(replay["common_size_max"], 0)


if __name__ == "__main__":
    unittest.main()
