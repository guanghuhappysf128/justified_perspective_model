"""Exercise Python JPM action costs through parsing, grounding, search and replay."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jp"))

from epistemic_model import EpistemicModel
from pddl_model import Problem
from pddl_parser import PDDLParser
from search_algorithms.astar import astar
from search_algorithms.bfs import bfs
from search_algorithms.bfsdc import bfsdc
from search_algorithms.bfsdcu import bfsdcu
from search_algorithms.greedy import greedy
from search_algorithms.ngreedy import ngreedy
from search_algorithms.solution_finder import solution_finder


def move(name, start, end, cost_field=""):
    return f"""(:action {name}
        :parameters (?a - agent)
        :precondition ((= (pos ?a) {start}))
        :effect ((assign (pos ?a) {end}))
        {cost_field}
    )"""


def make_problem(*actions, initial=0, external=None):
    domain = f"""(define (domain travel)
        (:types
            agent)
        (:functions (pos ?a - agent))
        {" ".join(actions)}
    )"""
    problem = f"""(define (problem trip)
        (:domain travel)
        (:agents
            a - agent)
        (:objects)
        (:init (assign (pos a) {initial}))
        (:goal (and (= (pos a) 2)))
        (:ranges (pos integer [0,3]))
        (:rules)
    )"""
    parser = PDDLParser([])
    parsed = parser.domainParser(parser.formatDocument(domain))
    _, _, entities, types, schemas, actions, rules, functions, state, goals, nesting = (
        parser.problemParser(parser.formatDocument(problem), *parsed)
    )
    model = EpistemicModel([], entities, functions, schemas, types, external, nesting)
    return Problem(entities, types, schemas, actions, rules, functions, state, goals, model, external, handlers=[])


class ActionCostTests(unittest.TestCase):
    def assert_plan(self, result, plan, cost):
        self.assertTrue(result["solvable"])
        self.assertEqual(result["plan"], plan)
        self.assertEqual(result["path_length"], len(plan))
        self.assertEqual(result["plan_cost"], cost)

    def test_unit_cost_by_default(self):
        problem = make_problem(move("depart", 0, 1), move("arrive", 1, 2))
        result = bfsdc([], "bfsdc").searching(problem, 5, 1)
        self.assert_plan(result, ["depart a", "arrive a"], 2)

    def test_longer_cheaper_plan_with_zero_cost_cycle(self):
        problem = make_problem(
            move("wait", 0, 0, ":cost 0"),
            move("direct", 0, 2, ":cost 7"),
            move("depart", 0, 1, ":cost 3"),
            move("arrive", 1, 2, ":cost 0"),
        )
        for algorithm in (bfs, bfsdc, bfsdcu, astar, solution_finder):
            with self.subTest(algorithm=algorithm.__name__):
                result = algorithm([], algorithm.__name__).searching(problem, 5, 1)
                self.assert_plan(result, ["depart a", "arrive a"], 3)

    def test_greedy_reports_zero_cost_for_nonempty_plan(self):
        problem = make_problem(move("direct", 0, 2, ":cost 0"))
        for algorithm in (greedy, ngreedy):
            with self.subTest(algorithm=algorithm.__name__):
                result = algorithm([], algorithm.__name__).searching(problem, 5, 1)
                self.assert_plan(result, ["direct a"], 0)

    def test_free_round_trip_can_change_a_later_epistemic_precondition(self):
        class Visibility:
            def checkVisibility(self, state, agent, var, *args):
                return state["pos a"] == 1

        # At position 0 the report action is inapplicable. The agent can remember
        # seeing position 1 even after returning to the same physical state.
        problem = make_problem(
            move("peek", 0, 1, ":cost 0"),
            move("back", 1, 0, ":cost 0"),
            move("go", 0, 3),
            """(:action report
                :parameters (?a - agent)
                :precondition ((= (pos ?a) 3) (= (@jp ("b [?a]") (pos ?a)) 1))
                :effect ((assign (pos ?a) 2)))""",
            external=Visibility(),
        )
        plan = ["peek a", "back a", "go a", "report a"]
        for price in (0, 1):
            problem.action_schemas["peek"].cost = price
            problem.action_schemas["back"].cost = price
            for algorithm in (bfs, bfsdc):
                with self.subTest(algorithm=algorithm.__name__, price=price):
                    planner = algorithm([], algorithm.__name__)
                    self.assert_plan(planner.validating(plan, problem, 5, 1), plan, 2 + 2 * price)
                    self.assert_plan(planner.searching(problem, 5, 1), plan, 2 + 2 * price)

    def test_cheaper_arrival_reopens_a_previously_expanded_state(self):
        problem = make_problem(
            move("first", 0, 1, ":cost 3"),
            move("detour", 0, 3),
            move("join", 3, 1),
            move("finish", 1, 2, ":cost 7"),
        )
        planner = astar([], "astar")
        # The heuristic makes A* expand position 1 before finding the cheaper route.
        planner.heuristic = lambda node, goals, problem: 3 if node.path[-1][1] == "detour a" else 0
        result = planner.searching(problem, 5, 1)
        self.assert_plan(result, ["detour a", "join a", "finish a"], 9)

    def test_reusing_planner_does_not_leak_a_previous_plan_cost(self):
        planner = bfsdc([], "bfsdc")
        trip = make_problem(move("direct", 0, 2, ":cost 7"))
        first = planner.searching(trip, 5, 1)
        self.assert_plan(planner.searching(trip, 5, 1), ["direct a"], 7)
        stuck = make_problem(move("wait", 0, 0, ":cost 0"))
        failure = planner.searching(stuck, 5, 1)
        self.assertFalse(failure["solvable"])
        self.assertIsNone(failure["plan_cost"])
        self.assert_plan(first, ["direct a"], 7)

    def test_replay_charges_every_step_including_actions_after_first_goal(self):
        problem = make_problem(
            move("direct", 0, 2, ":cost 7"),
            move("wait", 2, 2, ":cost 0"),
            move("stay", 2, 2),
        )
        plan = ["direct a", "wait a", "stay a", "stay a"]
        self.assert_plan(bfsdc([], "bfsdc").validating(plan, problem, 5, 1), plan, 9)
        invalid = bfsdc([], "bfsdc").validating(["direct a", "direct a"], problem, 5, 1)
        self.assertFalse(invalid["solvable"])
        self.assertIsNone(invalid["plan_cost"])

    def test_empty_plan_costs_zero(self):
        problem = make_problem(move("direct", 0, 2), initial=2)
        self.assert_plan(bfsdc([], "bfsdc").searching(problem, 5, 1), [], 0)
        self.assert_plan(bfsdc([], "bfsdc").validating([], problem, 5, 1), [], 0)

    def test_reject_invalid_costs(self):
        for field in (":cost -1", ":cost 1.5", ":cost x", ":cost", ":cost1", ":cost 1 :cost 2"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                make_problem(move("direct", 0, 2, field))


if __name__ == "__main__":
    unittest.main()
