"""Checks against the GJP definitions, independent of search and pruning."""

import itertools
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "jp")]

from benchmarks.group_number.group_number import ExternalFunction
from epistemic_model import EpistemicModel, UNKNOWN, UNSEEN
from group_belief import GroupEvaluation
from pddl_model import Problem
from pddl_parser import PDDLParser
from util import Condition, ConditionOperatorType, Ternary, parse_ep_query


def atom(variable, value, operator=ConditionOperatorType.EQUAL):
    result = Condition()
    result.condition_operator = operator
    result.condition_variable = variable
    result.target_value = value
    return result


def model_for(visible):
    class Observer:
        def checkVisibility(self, state, agent, variable, *_):
            return visible(state, agent, variable)

    return EpistemicModel([], {}, {}, {}, {}, Observer())


def reference(history, visible, members):
    """Direct last-observation search, prefix retrieval and counterfactual check."""
    result = []
    for t, state in enumerate(history):
        row = {}
        for v in state:
            def sees(s):
                return any(visible(s, i, v) for i in members)

            last = next((j for j in range(t, -1, -1) if sees(history[j])), -1)
            row[v] = UNKNOWN
            if last == -1:
                continue
            order = [*range(last, -1, -1), *range(last + 1, t + 1)]
            value = next((history[j][v] for j in order if history[j][v] != UNKNOWN), UNKNOWN)
            if value == state[v] or not sees({**state, v: value}):
                row[v] = value
        result.append(row)
    return result


class GroupBeliefTests(unittest.TestCase):
    def test_distributed_example_2(self):
        # A public phase encodes who has access at each step in Example 2.
        def visible(s, i, v):
            return (v == "phase" or (i == "a" and s["phase"] == 0)
                    or (i == "b" and s["phase"] == 1 and v == "y")
                    or (i == "c" and s["phase"] == 2 and v == "x"))

        history = [dict(phase=i, x=2*i+1, y=2*i+2) for i in range(3)]
        tree = GroupEvaluation(model_for(visible), history)
        for members, expected in (
            (("a", "b"), [(1, 2), (1, 4), (1, 4)]),
            (("b", "c"), [(UNKNOWN, UNKNOWN), (UNKNOWN, 4), (5, 4)]),
            (("a", "b", "c"), [(1, 2), (1, 4), (5, 4)]),
        ):
            projected = tree.histories[tree.project(tree.root, members)]
            self.assertEqual([(s["x"], s["y"]) for s in projected], expected)

    def test_number_example_3(self):
        folder = ROOT / "benchmarks" / "group_number"
        _, _, entities, types, schemas, actions, rules, functions, state, goals, base = (
            PDDLParser([]).run(folder / "domain.pddl", folder / "problem_n5.pddl")
        )
        external = ExternalFunction([])
        model = EpistemicModel([], entities, functions, schemas, types, external, base)
        problem = Problem(entities, types, schemas, actions, rules, functions, state,
                          goals, model, external, handlers=[])
        path = [(state, "")]
        for name in ("single_peek a", "return a", "subtraction1 c", "single_peek b"):
            legal, _ = problem.get_all_legal_actions(state, path, {})
            state = problem.generate_successor(state, legal[name], path)
            path.append((state, name))
        self.assertEqual(problem.is_goal(path)[0], 0)

        tree = GroupEvaluation(model, [s for s, _ in path])
        for query, value, expected in (
            ("+ b [a]", 2, Ternary.TRUE),
            ("+ b [b]", 1, Ternary.TRUE),
            ("+ db [a,b]", 1, Ternary.TRUE),
            ("+ db [b,a]", 2, Ternary.FALSE),
            ("+ eb [a,b]", 2, Ternary.FALSE),
            ("+ b [a] + cb [a,b]", 2, Ternary.TRUE),
            ("+ b [b] + cb [a,b]", 1, Ternary.TRUE),
        ):
            self.assertEqual(tree.evaluate(parse_ep_query(query), atom("num c", value)), expected)
        closure = tree.common(tree.root, ("a", "b"))
        histories = {tuple(s["num c"] for s in tree.histories[h]) for h in closure}
        self.assertEqual(histories, {
            (UNKNOWN, 2, 2, 2, 2),
            (UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, 1),
            (UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, 2),
        })
        self.assertEqual(model.common_stats["rounds_max"], 3)

    def test_counterfactual_and_visible_unknown(self):
        for seen, values, expected in (
            (2, [2, 1], [2, UNKNOWN]),
            (UNKNOWN, [7, UNKNOWN], [UNKNOWN, 7]),
            (UNKNOWN, [UNKNOWN, 7, 9], [UNKNOWN, 7, 7]),
            (0, [1, 2], [UNKNOWN, UNKNOWN]),
        ):
            m = model_for(lambda s, i, v: s[v] == seen)
            history = m.complete([{"x": value} for value in values])
            results = m.project(history, ("a",))
            self.assertEqual([s["x"] for s in results], expected)
        self.assertEqual(m.complete([{}, {"x": UNSEEN}]), [{"x": UNKNOWN}] * 2)

    def test_projection_matches_definition(self):
        # Every 3-step history over two bits and bottom, including variables
        # whose visibility depends on another variable and on their own value.
        def visible(s, i, v):
            return (s["x"] == 0 or s["y"] == 1) if i == "a" else s[v] == UNKNOWN

        m = model_for(visible)
        states = [{"x": x, "y": y} for x, y in itertools.product((0, 1, UNKNOWN), repeat=2)]
        for history in itertools.product(states, repeat=3):
            for members in (("a",), ("b",), ("a", "b")):
                self.assertEqual(m.project(history, members), reference(history, visible, members))

    def test_ternary_signs_and_singletons(self):
        m = model_for(lambda s, i, v: i == "a")
        history = [{"x": 1}]
        test = atom("x", 1)
        for op in ("b", "eb", "db", "cb"):
            self.assertEqual(m.eval_eq(f"+ {op} [a]", test, "", history, None, {}), Ternary.TRUE)
            self.assertEqual(m.eval_eq(f"+ {op} [b]", test, "", history, None, {}), Ternary.UNKNOWN)
        tree = GroupEvaluation(m, history)
        for query, expected in (
            ("+ eb [a,b]", Ternary.UNKNOWN),
            ("! eb [a,b]", Ternary.UNKNOWN),
            ("$ eb [a,b]", Ternary.TRUE),
            ("! db [a,b]", Ternary.FALSE),
            ("+ db [b,a] + eb [a,b]", Ternary.UNKNOWN),
            ("+ eb [a,b] $ b [b]", Ternary.TRUE),
        ):
            self.assertEqual(tree.evaluate(parse_ep_query(query), test), expected)
        self.assertEqual(tree.evaluate(parse_ep_query("! eb [a,b]"), atom("x", 0)), Ternary.TRUE)

    def test_common_belief_can_disagree_with_reality(self):
        m = model_for(lambda s, i, v: v == "open" or s["open"])
        tree = GroupEvaluation(m, [{"open": True, "x": 1}, {"open": False, "x": 0}])
        self.assertEqual(tree.evaluate(parse_ep_query("+ cb [a,b]"), atom("x", 1)), Ternary.TRUE)
        self.assertEqual(tree.evaluate(parse_ep_query("+ cb [b,a,a]"), atom("x", 0)), Ternary.FALSE)
        self.assertEqual(m.common_stats["calls"], 2)
        self.assertEqual(m.common_stats["computations"], 1)
        self.assertEqual(m.common_stats["size_max"], 1)


if __name__ == "__main__":
    unittest.main()
