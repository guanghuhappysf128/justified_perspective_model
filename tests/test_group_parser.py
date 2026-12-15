"""FPDDL query parsing, action grounding and scalar JP compatibility."""

from pathlib import Path
import unittest

from jp.pddl_parser import PDDLParser
from epistemic_model import EpistemicModel
from pddl_model import Problem
from util import ConditionOperatorType, Ternary, evaluation, parse_ep_query, special_value
from benchmarks.grapevine.grapevine import ExternalFunction


GRAPEVINE = Path(__file__).resolve().parents[1] / "benchmarks/grapevine"


def grapevine(extra_goal="", action="", spec=""):
    parser = PDDLParser([])
    domain = (GRAPEVINE / "domain.pddl").read_text()
    domain = domain.replace("(:action move_right", action + "\n(:action move_right")
    problem = (GRAPEVINE / "problem01_4ag_2g_1d.pddl").read_text()
    problem = problem.replace("(:goal (and", "(:goal (and\n" + extra_goal)
    problem = problem.replace("(:objects", spec + "\n(:objects")
    definitions = parser.domainParser(parser.formatDocument(domain))
    _, _, agents, types, schemas, actions, rules, functions, state, goals, base = (
        parser.problemParser(parser.formatDocument(problem), *definitions)
    )
    external = ExternalFunction([])
    model = EpistemicModel([], agents, functions, schemas, types, external, base)
    return Problem(agents, types, schemas, actions, rules, functions, state, goals,
                   model, external, handlers=[])


class GroupParserTests(unittest.TestCase):
    def test_signed_layers_and_member_sets(self):
        query = " + cb [b , a, b]  ! eb [a] $ db [c,b] + b [a] "
        self.assertEqual(parse_ep_query(query), (
            ("+", "cb", ("a", "b")), ("!", "eb", ("a",)),
            ("$", "db", ("b", "c")), ("+", "b", ("a",)),
        ))

    def test_rejects_invalid_and_unsupported_queries(self):
        for query in ("", "+ eb []", "+ eb [a,]", "+ db [a b]", "+ cb [a",
                      "b [a]", "- eb [a]", "+ b [a,b]", "+ qb [a]", "+ ck [a]",
                      "+ b [a] + ds [b,c]", "+ k [a] + eb [b,c]",
                      "+ eb [a,b] + s [b]", "+ eb [a,b] trailing"):
            with self.subTest(query=query), self.assertRaises(ValueError):
                parse_ep_query(query)
        with self.assertRaisesRegex(ValueError, "Group @jp"):
            grapevine('(= (@jp ("b [a] db [a,b]") (sharing)) 0)')

    def test_rejects_unknown_members_and_bounded_group_reasoning(self):
        for member in ("as", "missing", "?a"):
            goal = f'(= (@ep ("+ eb [a,{member}]") (= (sharing) 0)) ep.true)'
            with self.subTest(member=member), self.assertRaisesRegex(ValueError, "Unknown agent"):
                grapevine(goal)
        with self.assertRaisesRegex(ValueError, "bounded"):
            grapevine('(= (@ep ("+ cb [a,b]") (= (sharing) 0)) ep.true)',
                      spec="(:agent_spec (= (nesting a) 2) (= (nesting b) 2))")

    def test_grounded_precondition_and_variable_comparison(self):
        action = """
        (:action meet
            :parameters (?a - agent ?ab - agent)
            :precondition (and
                (= (@ep ("+ eb [?ab, ?a] + b [?a]") (= (agent_loc ?a) (agent_loc ?ab))) ep.true)
            )
            :effect (and (assign (sharing) 1))
        )"""
        problem = grapevine(action=action)
        self.assertTrue(problem.has_group_queries)
        state = problem.initial_state
        path = [(state, "")]
        legal, _ = problem.get_all_legal_actions(state, path, {})
        self.assertIn("meet a b", legal)
        self.assertIn("meet a a", legal)
        moved = problem.generate_successor(state, legal["move_right a"], path)
        legal, _ = problem.get_all_legal_actions(moved, path + [(moved, "move_right a")], {})
        self.assertNotIn("meet a b", legal)
        self.assertIn("meet b c", legal)
        bad = grapevine(action=action.replace("?ab - agent", "?ab - secret"))
        with self.assertRaisesRegex(ValueError, "Unknown agent"):
            bad.get_all_actions(bad.initial_state)

    def test_unknown_on_either_side_of_an_atom(self):
        for operator in ConditionOperatorType:
            for unknown in special_value:
                for left, right in ((unknown, 1), (1, unknown), (unknown, unknown)):
                    with self.subTest(operator=operator, left=left, right=right):
                        self.assertIs(evaluation(None, operator, left, right), Ternary.UNKNOWN)

    def test_group_precondition_inequality(self):
        # All agents see each location in this domain. An unimplemented
        # evaluator returning None used to admit the != alternative.
        for operator in ("eb", "db", "cb"):
            for comparison in ("=", "!="):
                action = f"""
                (:action test
                    :parameters (?i - agent)
                    :precondition (and
                        ({comparison} (@ep ("+ {operator} [?i,b]") (= (agent_loc ?i) 1)) ep.true)
                    )
                    :effect (and (assign (sharing) 1))
                )"""
                with self.subTest(op=operator, comparison=comparison):
                    problem = grapevine(action=action)
                    state = problem.initial_state
                    legal, _ = problem.get_all_legal_actions(state, [(state, "")], {})
                    self.assertEqual("test a" in legal, comparison == "=")

    def test_typed_goals_and_undetermined_scalar(self):
        extra = """
            (= (@jp ("b [a]") (agent_loc a)) 1)
            (= (@jp ("b [a]") (secret_value as)) 't')
            (= (@jp ("b [b]") (shared_value as)) jp.none)
            (= (@ep ("+ db [a,b]") (< (agent_loc a) 2)) ep.true)
            (= (@ep ("+ eb [a,b]") (!= (secret_value as) (shared_value as))) ep.unknown)
        """
        problem = grapevine(extra)
        self.assertTrue(problem.has_group_queries)
        remaining, results, _ = problem.is_goal([(problem.initial_state, "")])
        self.assertEqual(remaining, 2)  # Both original Grapevine goals are unmet.
        self.assertEqual(sum(results.values()), 5)

    def test_relay_uses_remembered_message_after_quiet(self):
        problem = grapevine()
        self.assertFalse(problem.has_group_queries)
        state = problem.initial_state
        path = [(state, "")]
        legal, _ = problem.get_all_legal_actions(state, path, {})
        self.assertNotIn("sharing_others_secret b as", legal)
        for name, expected in (("lying_own_secret a as", "f"), ("quiet as", "t"),
                               ("sharing_others_secret b as", "f")):
            legal, _ = problem.get_all_legal_actions(state, path, {})
            state = problem.generate_successor(state, legal[name], path)
            self.assertEqual(state["shared_value as"], expected)
            path.append((state, name))
