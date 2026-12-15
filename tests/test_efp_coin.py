"""Coin-specific partial observation, original-language goals, and action replay."""
import logging
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "jp"), str(ROOT)]

from search_algorithms.bfsdc import bfsdc
from tools.efp_comparison.coin import load


SMALL = """
fluent tail, looking_b; agent a,b,c;
action peek_a, shout_tail_a, open_b;
executable peek_a;
peek_a determines tail;
a observes peek_a;
b aware_of peek_a if looking_b;
executable shout_tail_a if B(a, tail), tail;
shout_tail_a announces tail;
a observes shout_tail_a;
b observes shout_tail_a if looking_b;
executable open_b if B(b, tail), tail;
open_b causes -looking_b;
b observes open_b;
initially C([a,b,c], looking_b);
initially tail, looking_b;
"""


class CoinTest(unittest.TestCase):
    def problem(self, goal):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = Path(tmp.name) / "coin.txt"
        source.write_text(SMALL + f"goal {goal};\n% Executed actions: fake_action")
        return load(source)

    def test_search_uses_source_preconditions_and_partial_observers(self):
        problem = self.problem("C([a,b], tail)")
        self.assertEqual(set(problem.ground_actions), {"peek_a", "shout_tail_a", "open_b"})
        root = [(problem.initial_state, "")]
        legal, _ = problem.get_all_legal_actions(root[-1][0], root, {})
        self.assertEqual(set(legal), {"peek_a"})
        after = problem.generate_successor(root[-1][0], legal["peek_a"], root)
        root.append((after, "peek_a"))
        legal, _ = problem.get_all_legal_actions(after, root, {})
        self.assertEqual(set(legal), {"peek_a", "shout_tail_a"})
        self.assertTrue(after["learned_a"])
        self.assertFalse(after["learned_b"])
        self.assertFalse(after["learned_c"])
        result = bfsdc([logging.NullHandler()], "bfsdc").searching(problem, 10, 1, max_depth=2)
        self.assertEqual(result["plan"], ["peek_a", "shout_tail_a"])
        self.assertEqual(result["running"], "SUCC")
        all_agents = self.problem("C([a,b,c], tail)")
        replay = bfsdc([], "bfsdc").validating(result["plan"], all_agents, 10, 1)
        self.assertEqual(list(replay["goal_values"].values()), ["UNKNOWN"])

    def test_partial_witness_knows_the_peeker_learned_whether(self):
        # The observer does not see the value, but ceases to believe the
        # peeker is ignorant. Simply testing a nested UNKNOWN gives the wrong result.
        goal = "B(b, ((-B(a, tail)), (-B(a, (-tail)))))"
        search = bfsdc([], "bfsdc")
        self.assertTrue(search.validating([], self.problem(goal), 10, 1)["valid"])
        self.assertFalse(search.validating(["peek_a"], self.problem(goal), 10, 1)["valid"])
        # C was oblivious. From C's perspective A still does not know whether.
        self.assertTrue(search.validating(["peek_a"], self.problem(goal.replace("B(b,", "B(c,")), 10, 1)["valid"])

    def test_pinned_group_witnesses_when_available(self):
        suites = {
            "efp-source/Coin_In_The_Box": (5, 6, 7),
            "efp-deep-source/CoinBox_Rich": (6, 7, 10, 13, 15, 18, 21, 23),
        }
        data = ROOT.parent / "results"
        if not all((data / folder).is_dir() for folder in suites):
            self.skipTest("Original EFP input corpora are outside the JPM repository")
        for suite, numbers in suites.items():
            for number in numbers:
                with self.subTest(suite=suite, instance=number):
                    source = data / suite / f"Coin_in_the_Box__pl_{number}.txt"
                    plan = re.search(r"Executed actions:\s*([^%]+)", source.read_text())[1].split()
                    problem = load(source)
                    search = bfsdc([], "bfsdc")
                    replay = search.validating(plan, problem, 10, 1)
                    self.assertTrue(replay["valid"], replay)
                    self.assertTrue(all(replay["goal_results"].values()))
                    self.assertFalse(search.validating(plan[:-1], problem, 10, 1)["valid"])


if __name__ == "__main__":
    unittest.main()
