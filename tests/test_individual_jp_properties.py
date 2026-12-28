"""Bounded checks of Definitions 1–3, with an independent, literal oracle."""

import sys
import unittest
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "jp"))

from individual_belief import ABSENT, UNKNOWN, IndividualBeliefModel, project, retrieve


def literal_jp(history, observe):
    """Search both intervals anew at each cell, without using the production sweeps."""
    observations = [observe(s) for s in history]

    def cell(t, v):
        sightings = [j for j, o in enumerate(observations) if v in o]
        past = max((j for j in sightings if j <= t), default=-1)
        future = min((j for j in sightings if j > t), default=len(history))
        for source, interval in ((past, range(past + 1, t + 1)), (future, range(t, future))):
            if 0 <= source < len(history):
                candidate = history[source][v]
                if all(v not in observe(observations[j] | {v: candidate}) for j in interval):
                    return candidate
        return UNKNOWN

    return [{v: cell(t, v) for v in state} for t, state in enumerate(history)]


class Display:
    """Mode is public. Alarm mode reveals precisely value 1."""

    def checkVisibility(self, state, agent, variable, *args):
        return (variable == "mode" or state.get("mode") == "peek"
                or (state.get("mode") == "alarm" and state.get("x") == 1))

    def observe(self, state):
        return {v: e for v, e in state.items() if self.checkVisibility(state, "a", v)}


class IndividualJPProperties(unittest.TestCase):
    def test_retrieval_is_total_and_never_skips_unknowns(self):
        history = [{"x": 1}, {}, {"x": ABSENT}, {"x": UNKNOWN}, {"x": 0}]
        self.assertEqual([retrieve(history, t, "x") for t in range(-1, 6)],
                         [UNKNOWN, 1, UNKNOWN, UNKNOWN, UNKNOWN, 0, UNKNOWN])
        self.assertIs(retrieve([], 0, "x"), UNKNOWN)

    def test_sweeps_match_definition_and_preserve_observations(self):
        display = Display()
        model = IndividualBeliefModel([], {}, {}, {}, {}, display)
        states = [dict(mode=m, x=x) for m, x in
                  product(("peek", "hidden", "alarm", UNKNOWN), (0, 1, UNKNOWN))]
        checked = 0
        for length in range(1, 5):
            for history in product(states, repeat=length):
                row = model.perspective("a", history)
                self.assertEqual(row, literal_jp(history, display.observe), history)
                self.assertEqual([display.observe(s) for s in row],
                                 [display.observe(s) for s in history], history)
                self.assertEqual(model.perspective("a", row), row, history)

                # A one-step extension can fill unknowns, never replace concrete
                # cells of a single projection. The newest cell has no hindsight.
                prefix = model.perspective("a", history[:-1])
                for old, new in zip(prefix, row):
                    for v, e in old.items():
                        if e is not UNKNOWN:
                            self.assertEqual(new[v], e, history)
                last = display.observe(history[-1])
                expected = last.get("x", UNKNOWN)
                if "x" not in last and prefix:
                    memory = prefix[-1]["x"]
                    if "x" not in display.observe(last | {"x": memory}):
                        expected = memory
                self.assertEqual(row[-1]["x"], expected, history)
                checked += 1
        self.assertEqual(checked, 22620)

    def test_consistency_checks_use_only_evidence_and_one_candidate(self):
        history = [dict(x=x, private=42, peek=(x == 2)) for x in (1, 0, 0, 0, 2)]
        observations = [dict(x=1, peek=False), dict(peek=False),
                        dict(private=ABSENT, peek=False), dict(peek=False), dict(x=2, peek=True)]
        before = [s.copy() for s in observations]
        checks = []

        def visible(state, variable):
            self.assertEqual(set(state), {"x", "peek"})
            checks.append(state[variable])
            return state["peek"] or state[variable] == 1

        row = project(history, observations, visible)
        self.assertEqual([s["x"] for s in row], [1, 2, 2, 2, 2])
        self.assertTrue(all(s["private"] is UNKNOWN for s in row))
        self.assertEqual(observations, before)
        self.assertEqual(checks, [1, 2, 2, 2])

    def test_backward_sweep_stops_at_contradiction(self):
        display = Display()
        model = IndividualBeliefModel([], {}, {}, {}, {}, display)
        history = [dict(mode=m, x=x) for m, x in
                   [("hidden", 0), ("alarm", 0), ("hidden", 0), ("peek", 1)]]
        self.assertEqual([s["x"] for s in model.perspective("a", history)],
                         [UNKNOWN, UNKNOWN, 1, 1])

    def test_no_return_after_contradiction_and_no_overwrite_of_blind_memory(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Display())
        history = [dict(mode=m, x=x) for m, x in (
            ("peek", 1), ("alarm", 0), ("hidden", 0), ("peek", UNKNOWN),
            ("hidden", 0), ("peek", 0), ("hidden", 1), ("peek", 1))]
        self.assertEqual([s["x"] for s in model.perspective("a", history)],
                         [1, UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, 0, 0, 1])

    def test_single_variable_value_dependent_visibility(self):
        class Alarm:
            def get1o(self, state, agent):
                return {"x": 3} if state.get("x") == 3 else {}

        model = IndividualBeliefModel([], {}, {}, {}, {}, Alarm())
        history = [{"x": x} for x in (2, 3, 4, 4)]
        self.assertEqual([s["x"] for s in model.perspective("a", history)],
                         [UNKNOWN, 3, UNKNOWN, UNKNOWN])

    def test_observation_contract_and_empty_history(self):
        self.assertEqual(project([], [], None), [])
        for history, observations in (
            ([{"x": 1}], []),
            ([{"x": 1}, {}], [{}, {}]),
            ([{"x": 1}], [{"x": 0}]),
            ([{"x": 1}], [{"y": UNKNOWN}]),
        ):
            with self.subTest(history=history, observations=observations):
                with self.assertRaises(ValueError):
                    project(history, observations, None)

    def test_joint_visibility_without_property_four_can_break_preservation(self):
        # Both variables become visible together, neither in isolation.
        def observe(state):
            return state.copy() if state.get("x") == state.get("y") == 1 else {}

        history = [dict(x=1, y=1), dict(x=0, y=0)]
        row = project(history, list(map(observe, history)), lambda s, v: v in observe(s))
        self.assertEqual(observe(history[1]), {})
        self.assertEqual(observe(row[1]), dict(x=1, y=1))
