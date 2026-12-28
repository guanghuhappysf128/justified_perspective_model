"""Worked examples for ordinary composition of individual perspectives."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jp"))

from individual_belief import ABSENT, UNKNOWN, IndividualBeliefModel
from util import Condition, ConditionOperatorType, Ternary


class Number:
    def __init__(self, private_alarm=False):
        self.private_alarm = private_alarm

    def checkVisibility(self, state, agent, variable, *args):
        if variable != "v" or state.get(agent) is True:
            return True
        if agent == "a":
            return state.get("v") == 3
        return self.private_alarm and state.get("v") == 4


def number_history():
    return [dict(a=t in (1, 9), b=t in (3, 7), v=v)
            for t, v in enumerate([2] * 5 + [3] + [4] * 4)]


def predicate(value, operator=ConditionOperatorType.EQUAL):
    condition = Condition()
    condition.condition_variable = "v"
    condition.condition_operator = operator
    condition.target_value = value
    return condition


def values(row):
    return [state["v"] for state in row]


class IndividualBeliefExamples(unittest.TestCase):
    def test_number_at_each_horizon_and_both_query_interfaces(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Number())
        history = number_history()
        for n in (7, 8, 9):
            with self.subTest(horizon=n):
                states = history[:n + 1]
                a = model.perspective("a", states)
                b = model.perspective("b", a)
                learned = 4 if n == 9 else UNKNOWN
                self.assertEqual(values(a), [2] * 5 + [3] + [learned] * (n - 5))
                self.assertEqual(values(b), [2] * 7 + [learned] * (n - 6))
                self.assertEqual(model.perspective("a", a), a)
                self.assertEqual(model.perspective("b", b), b)
                cache = {}
                model.generate_ps_from_jp_query("b [a] b [b]", "", states, None, cache)
                self.assertEqual(cache["f [a] "], a)
                self.assertEqual(cache["f [a] f [b] "], b)
                for reuse in ({}, cache):
                    result = model.eval_eq("+ b [a] + b [b]", predicate(4), "", states, None, reuse)
                    self.assertEqual(result, Ternary.TRUE if n == 9 else Ternary.UNKNOWN)
        self.assertEqual(history, number_history())

    def test_private_alarm_uses_unmarked_composition(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Number(private_alarm=True))
        history = number_history()[:7]
        a = model.perspective("a", history)
        self.assertIs(a[-1]["v"], UNKNOWN)
        self.assertEqual(values(model.perspective("b", a)), [2] * 7)
        self.assertEqual(model.perspective("b", history)[-1]["v"], 4)
        answer = model.eval_eq("+ b [a] + b [b]", predicate(2), "", history, None, {})
        self.assertEqual(answer, Ternary.TRUE)

    def test_hindsight_about_visibility_can_revise_a_concrete_nested_cell(self):
        class Monitor:
            def checkVisibility(self, state, agent, variable, *args):
                if agent == "a":
                    return variable != "monitor" or state.get("mode") == "audit"
                return (variable != "v" or state.get("mode") == "public"
                        or state.get("monitor") == 1)

        model = IndividualBeliefModel([], {}, {}, {}, {}, Monitor())
        history = [dict(mode=mode, monitor=1, v=x) for mode, x in
                   [("public", 0), ("private", 0), ("private", 1), ("audit", 1)]]
        before = model.perspective("a", history[:-1])
        after = model.perspective("a", history)
        self.assertEqual([s["monitor"] for s in before], [UNKNOWN] * 3)
        self.assertEqual([s["monitor"] for s in after], [1] * 4)
        self.assertEqual(values(model.perspective("b", before)), [0, 0, 0])
        self.assertEqual(values(model.perspective("b", after)), [0, 0, 1, 1])

    def test_dense_absence_and_a_blind_sighting_are_different(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Number())
        history = [dict(a=True, b=False, v=2), dict(a=False, b=True, v=UNKNOWN)]
        self.assertIs(model.get1o(history[-1], "a")["v"], ABSENT)
        self.assertIs(model.get1o(history[-1], "b")["v"], UNKNOWN)
        self.assertEqual(model.eval_eq("+ s [a]", predicate(2), "", history, None, {}),
                         Ternary.FALSE)
        self.assertEqual(model.eval_eq("+ s [b]", predicate(2), "", history, None, {}),
                         Ternary.TRUE)
        # A missing input assignment from a dense observation is completed
        # with an unknown before the next agent checks visibility.
        partial = [dict(a=False, b=True, v=ABSENT)]
        self.assertIs(model.perspective("b", partial)[0]["v"], UNKNOWN)

    def test_unknown_comparisons_and_explicit_absence_tests(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Number())
        history = [dict(a=False, b=True, v=2, other=UNKNOWN)]

        def query(agent, cond):
            return model.eval_eq(f"+ b [{agent}]", cond, "", history, None, {})

        for op in (ConditionOperatorType.EQUAL, ConditionOperatorType.NOT_EQUAL,
                   ConditionOperatorType.LESS):
            self.assertEqual(query("a", predicate(2, op)), Ternary.UNKNOWN)
            cond = predicate(None, op)
            cond.target_variable = "other"
            for agent in ("a", "b"):
                self.assertEqual(query(agent, cond), Ternary.UNKNOWN)
        self.assertEqual(query("a", predicate(UNKNOWN)), Ternary.TRUE)
        self.assertEqual(query("b", predicate(UNKNOWN)), Ternary.FALSE)
        self.assertEqual(query("b", predicate(1, ConditionOperatorType.NOT_EQUAL)), Ternary.TRUE)
        self.assertEqual(query("a", predicate(UNKNOWN, ConditionOperatorType.NOT_EQUAL)),
                         Ternary.FALSE)
