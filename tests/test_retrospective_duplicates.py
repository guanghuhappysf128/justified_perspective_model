"""Duplicate checks must preserve answers after the same future observations."""

import sys
import unittest
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "jp"), str(ROOT / "tools")]

from check_communication_privacy import load_problem, step
from epistemic_model import EpistemicModel
from individual_belief import ABSENT, UNKNOWN, IndividualBeliefModel
from retrospective_key import retrospective_history_key
from search_algorithms.astar import astar
from search_algorithms.bfsdc import bfsdc
from search_algorithms.bfsdcu import bfsdcu
from search_algorithms.greedy import greedy
from search_algorithms.ngreedy import ngreedy
from search_algorithms.solution_finder import solution_finder
from util import Condition, ConditionOperatorType, ConditionType, make_hashable


def equals(variable, value):
    condition = Condition()
    condition.condition_type = ConditionType.ONTIC
    condition.condition_operator = ConditionOperatorType.EQUAL
    condition.condition_variable = variable
    condition.target_value = value
    return condition


def coin(model_class, *, action_only=False, target="head"):
    """A must peek last. Reaching the goal requires B's earlier round trip."""
    problem = load_problem(ROOT / "benchmarks/coin/problem_01.pddl", model_class)
    nested = next(iter(problem.goals.values()))
    nested.condition_formula.ep_query = "+ b [a] + b [b]"
    nested.condition_formula.ep_varphi.target_value = target
    problem.action_schemas["return"].preconditions["only b"] = equals("peeking b", "t")
    if action_only:
        # The only nested query is in an action disabled at both merged nodes.
        turn = problem.action_schemas["turn_coin"]
        turn.preconditions["a peeks"] = equals("peeking a", "t")
        turn.preconditions["nested"] = nested
        problem.goals = {"turn": equals("coin c", "tail")}
    else:
        del problem.action_schemas["turn_coin"]
    return problem


def cache_for(model, history, query="b [a] b [b]"):
    cache = {}
    model.generate_ps_from_jp_query(query, "", history, None, cache)
    return cache


def latest(cache):
    return make_hashable({key: row[-1] for key, row in cache.items()})


class Display:
    def checkVisibility(self, state, agent, variable, *args):
        if variable != "v":
            return True
        return state.get("peek") == agent or (
            agent == "a" and state.get("armed") and state["v"] == 4)


class RetrospectiveDuplicates(unittest.TestCase):
    def test_public_peek_bit_survives_return_without_changing_belief(self):
        problem = coin(IndividualBeliefModel)
        model = problem.epistemic_model
        path = [(problem.initial_state, "")]
        first = cache_for(model, [problem.initial_state])
        self.assertFalse(model.duplicate_history_key(first))
        for action in ("peek b", "return b"):
            step(problem, path, action)
        cache = cache_for(model, [state for state, _ in path])
        self.assertEqual(latest(first), latest(cache))
        self.assertIs(cache["f [a] o [b] "][-2]["coin c"], UNKNOWN)
        self.assertIs(cache["f [a] o [b] "][-1]["coin c"], ABSENT)
        self.assertEqual(model.duplicate_history_key(cache), {("f [a] f [b] ", "coin c")})
        step(problem, path, "peek a")
        resolved = cache_for(model, [state for state, _ in path])
        self.assertEqual(resolved["f [a] f [b] "][-1]["coin c"], "head")
        self.assertFalse(model.duplicate_history_key(resolved))

    def test_public_cues_keep_separate_bits_at_each_belief_level(self):
        problem = coin(IndividualBeliefModel)
        model = problem.epistemic_model
        path = [(problem.initial_state, "")]
        step(problem, path, "peek b")
        history = [s for s, _ in path]
        row = cache_for(model, history, "b [a] b [b] b [b]")
        self.assertEqual(model.duplicate_history_key(row),
                         {("f [a] f [b] ", "coin c"), ("f [a] f [b] f [b] ", "coin c")})
        mixed = cache_for(model, history, "b [a] k [b] b [b]")
        self.assertTrue(retrospective_history_key(mixed))
        self.assertEqual(model.duplicate_history_key(mixed), retrospective_history_key(mixed))

    def test_thief_uses_public_cues_and_private_communication_keeps_history(self):
        problem = load_problem(ROOT / "benchmarks/thief/problem1_t_00000.pddl", IndividualBeliefModel)
        model = problem.epistemic_model
        row = cache_for(model, [problem.initial_state], "b [t] b [g]")
        self.assertEqual(model.duplicate_history_key(row), {("f [t] f [g] ", "existing g")})
        for domain in ("corridor", "new_corridor", "grapevine"):
            source = next((ROOT / "benchmarks" / domain).glob("problem01_*.pddl"))
            problem = load_problem(source, IndividualBeliefModel)
            model = problem.epistemic_model
            row = cache_for(model, [problem.initial_state], "b [b] b [c]")
            self.assertTrue(retrospective_history_key(row))
            self.assertEqual(model.duplicate_history_key(row), retrospective_history_key(row))

    def test_peek_return_plan_survives_duplicate_checking(self):
        plan = ["peek b", "return b", "peek a"]
        for cls in (IndividualBeliefModel, EpistemicModel):
            problem = coin(cls)
            for algorithm in (bfsdc, bfsdcu, astar, greedy, ngreedy, solution_finder):
                with self.subTest(model=cls.__name__, algorithm=algorithm.__name__):
                    planner = algorithm([], algorithm.__name__)
                    result = planner.searching(problem, 5, 1)
                    self.assertEqual(result["plan"], plan)
                    self.assertEqual(result["plan_cost"], 3)
                    self.assertTrue(planner.validating(plan, problem, 5, 1)["solvable"])

    def test_repeated_peeks_eventually_merge_even_when_goal_is_unreachable(self):
        for cls in (IndividualBeliefModel, EpistemicModel):
            problem = coin(cls, target="tail")
            result = bfsdc([], "bfsdc").searching(problem, 5, 1)
            self.assertFalse(result["solvable"])
            self.assertNotIn(result.get("running"), ("TIMEOUT", "MEMORYOUT"))
            self.assertGreater(result["pruned_by_visited"], 0)
            self.assertLess(result["expanded"], 12)

    def test_disabled_precondition_also_protects_the_round_trip(self):
        for cls in (IndividualBeliefModel, EpistemicModel):
            problem = coin(cls, action_only=True)
            planner = bfsdc([], "bfsdc")
            result = planner.searching(problem, 5, 1)
            self.assertEqual(result["plan"], ["peek b", "return b", "peek a", "turn_coin c"])
            self.assertTrue(planner.validating(result["plan"], problem, 5, 1)["solvable"])

    def test_one_seen_bit_misses_which_side_of_the_alarm_b_peeked_on(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Display())

        def trace(peek):
            return [dict(v=v, peek="b" if t == peek else "-", armed=t == 2)
                    for t, v in enumerate([4, 4, 2, 4, 4])]

        def ever_seen(cache):
            return {key: {v for obs in row for v, e in obs.items() if e is not ABSENT}
                    for key, row in cache.items() if "o [" in key}

        early, late = trace(1), trace(3)
        left, right = cache_for(model, early), cache_for(model, late)
        self.assertEqual(early[-1], late[-1])
        self.assertEqual(latest(left), latest(right))
        self.assertEqual(ever_seen(left), ever_seen(right))
        self.assertIn("v", ever_seen(left)["f [a] o [b] "])
        self.assertNotEqual(model.duplicate_history_key(left), model.duplicate_history_key(right))

        reveal = [dict(v=4, peek="a", armed=False)]
        for history, expected in ((early, UNKNOWN), (late, 4)):
            cache = cache_for(model, history + reveal)
            self.assertEqual([s["v"] for s in cache["f [a] "]], [UNKNOWN] * 3 + [4] * 3)
            self.assertEqual(cache["f [a] f [b] "][-1]["v"], expected)

    def test_no_profile_for_first_level_or_fully_resolved_outer_belief(self):
        model = IndividualBeliefModel([], {}, {}, {}, {}, Display())
        history = [dict(v=2, peek="b", armed=False)]
        self.assertFalse(model.duplicate_history_key(cache_for(model, history, "b [a]")))
        self.assertTrue(model.duplicate_history_key(cache_for(model, history)))
        history.append(dict(v=2, peek="a", armed=False))
        self.assertFalse(model.duplicate_history_key(cache_for(model, history)))

    def test_inner_hindsight_still_matters_when_the_outer_level_is_resolved(self):
        class PublicObserver(Display):
            def checkVisibility(self, state, agent, variable, *args):
                return agent == "c" or super().checkVisibility(state, agent, variable, *args)

        model = IndividualBeliefModel([], {}, {}, {}, {}, PublicObserver())
        blank, peek_b, peek_a = [dict(v=2, peek=who, armed=False) for who in "-ba"]
        query = "b [c] b [a] b [b]"
        left = cache_for(model, [blank], query)
        right = cache_for(model, [blank, peek_b, blank], query)
        self.assertEqual(latest(left), latest(right))
        self.assertNotEqual(model.duplicate_history_key(left), model.duplicate_history_key(right))
        key = "f [c] f [a] f [b] "
        self.assertIs(cache_for(model, [blank, peek_a], query)[key][-1]["v"], UNKNOWN)
        self.assertEqual(cache_for(model, [blank, peek_b, blank, peek_a], query)[key][-1]["v"], 2)

    def test_merged_histories_agree_under_all_short_continuations(self):
        alphabet = [dict(v=2, peek="b", armed=False), dict(v=4, peek="c", armed=False),
                    dict(v=2, peek="-", armed=True), dict(v=4, peek="a", armed=False)]
        suffixes = list(product(alphabet, repeat=1)) + list(product(alphabet, repeat=2))
        for cls in (IndividualBeliefModel, EpistemicModel):
            model = cls([], {}, {}, {}, {}, Display(), None)
            query = "b [a] b [b] b [c]"
            representatives = {}
            merged = 0
            for size in range(1, 5):
                for history in product(alphabet, repeat=size):
                    cache = cache_for(model, history, query)
                    key = (make_hashable(history[-1]), latest(cache), model.duplicate_history_key(cache))
                    if key not in representatives:
                        representatives[key] = history
                        continue
                    other = representatives[key]
                    for suffix in suffixes:
                        self.assertEqual(latest(cache_for(model, history + suffix, query)),
                                         latest(cache_for(model, other + suffix, query)),
                                         (cls.__name__, history, other, suffix))
                    merged += 1
            self.assertGreater(merged, 100)
