"""CC compilation, private/public observations and native JPM search."""

from pathlib import Path
import re
import tempfile
import unittest

from tools.efp_comparison.cc import load
from search_algorithms.bfsdc import bfsdc


FIXTURE = """
% A plan written here must have no operational effect: tell, check, left.
agent a,b,c;
fluent left_side, right_side, p, q, r;
action left, check_a, check_b, tell, tell_b_only;
executable left if -left_side, B(a,-left_side);
left causes -right_side if right_side;
left causes left_side if right_side;
a observes left; b observes left; c observes left;
executable check_a if B(a,left_side); check_a determines q; a observes check_a;
executable check_b if B(b,left_side); check_b determines p; b observes check_b;
executable tell if B(a,p); tell announces p;
a observes tell; b observes tell; c observes tell;
executable tell_b_only if B(a,p); tell_b_only announces p; b observes tell_b_only;
initially right_side,-left_side,p,-q,r;
initially C([a,b,c],right_side); initially C([a,b,c],-left_side);
initially C([a,b,c], (p,-q) | (-p,q));
goal C([a,b],p);
goal B(a,((-B(b,r)),(-B(b,-r))));
"""


def node(problem, names):
    path = [(problem.initial_state, "")]
    for name in names:
        state = path[-1][0]
        legal, _ = problem.get_all_legal_actions(state, path, {})
        if name not in legal:
            raise AssertionError(f"{name!r} not legal after {path[-1][1]!r}")
        path.append((problem.generate_successor(state, legal[name], path), name))
    return path


class CCAdapterTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.source = Path(self.directory.name) / "ground.txt"

    def problem(self, text=FIXTURE):
        self.source.write_text(text)
        return load(self.source)

    def test_search_replay_and_public_simultaneous_update(self):
        p = self.problem()
        self.assertEqual(p.initial_world_count, 4)
        self.assertEqual(set(p.ground_actions), {"left", "check_a", "check_b", "tell", "tell_b_only"})
        self.assertEqual(set(p.get_all_legal_actions(p.initial_state, [(p.initial_state, "")], {})[0]), {"left"})
        final = node(p, ["left"])[-1][0]
        self.assertTrue(final["left_side"])
        self.assertFalse(final["right_side"])
        results = bfsdc([], "cc-test").searching(p, 15, 1000, max_depth=3)
        self.assertEqual(results["running"], "SUCC")
        self.assertEqual(results["plan"], ["left", "check_a", "tell"])
        self.assertTrue(bfsdc([], "cc-test").validating(results["plan"], p, 15, 1000)["valid"])

    def test_private_sensing_and_nonpublic_announcement(self):
        p = self.problem(FIXTURE + """
          goal B(a,p); goal B(b,p); goal B(a,((-B(b,p)),(-B(b,-p))));
          goal B(c,p); goal B(a,-q);""")
        def values(actions):
            return p.is_goal(node(p, actions))[1]
        private = ["left", "check_a"]
        known = values(private)
        self.assertTrue(known["B(a,-q)"])  # Sensing a false fact is informative.
        self.assertTrue(known["B(a,p)"])   # Deduced from common initial constraint.
        self.assertFalse(known["B(b,p)"])
        for b_learns in ("check_b", "tell_b_only"):
            known = values(private + [b_learns])
            self.assertTrue(known["B(b,p)"])
            self.assertFalse(known["B(c,p)"])
            self.assertTrue(known["B(a,((-B(b,p)),(-B(b,-p))))"])
            self.assertFalse(known["C([a,b],p)"])
        known = values(private + ["tell"])
        self.assertTrue(known["C([a,b],p)"])
        self.assertTrue(known["B(c,p)"])
        self.assertFalse(known["B(a,((-B(b,p)),(-B(b,-p))))"])

    def test_joint_evidence_and_common_constraints(self):
        # A privately observed fact and one public fact can jointly entail
        # another static fact even when neither observation alone entails it.
        text = FIXTURE.replace("(p,-q) | (-p,q)",
                               "(p,-q,r) | (-p,-q,-r) | (-p,q,r)")
        text = text.replace("goal C([a,b],p);",
                            "goal B(a,p); goal B(c,p); goal C([a,c],p);")
        text = text.replace("check_b determines p", "check_b determines r")
        text = text.replace("tell if B(a,p); tell announces p",
                            "tell if B(b,r); tell announces r")
        p = self.problem(text)
        path = node(p, ["left", "check_a", "check_b", "tell"])
        both = p.is_goal(path)[1]
        self.assertFalse(p.is_goal(path[:-1])[1]["B(a,p)"])
        self.assertTrue(both["B(a,p)"])
        self.assertFalse(both["B(c,p)"])
        self.assertFalse(both["C([a,c],p)"])

    def test_fail_closed_outside_supported_audiences_and_initial_states(self):
        with self.assertRaisesRegex(ValueError, "information event"):
            self.problem(FIXTURE.replace("b observes tell_b_only;",
                                         "b observes tell_b_only; c observes tell_b_only;"))
        with self.assertRaisesRegex(ValueError, "common.*positions"):
            self.problem(FIXTURE.replace("initially C([a,b,c],right_side);", ""))
        with self.assertRaisesRegex(ValueError, "complementary beliefs"):
            self.problem(FIXTURE.replace("-B(b,-r)", "-B(b,-p)"))

    def test_pinned_corpora_when_staged(self):
        root = Path(__file__).resolve().parents[2] / "results"
        corpora = [root / "efp-source/CC", root / "efp-deep-source/CC"]
        if not all(x.is_dir() for x in corpora):
            self.skipTest("Optional original EFP and deep corpora are not staged")
        checked = []
        for folder in corpora:
            for src in sorted(folder.rglob("*.txt")):
                raw = re.sub(r"%[^\n]*", "", src.read_text())
                if not re.search(r"^goal\s+C\(", raw, re.M):
                    continue
                with self.subTest(src=src.name):
                    p = load(src)
                    declarations = [s.strip() for s in raw.split(";")]
                    names = {a.strip() for s in declarations if s.startswith("action ")
                             for a in s[7:].split(",")}
                    self.assertEqual(set(p.ground_actions), names)
                    self.assertEqual(len(p.goals), sum(s.startswith("goal ") for s in declarations))
                    self.assertTrue(p.has_group_queries)
                    if "CC_2_4_4" in src.name:
                        self.assertEqual(p.initial_world_count, 4096)
                    if "CC_2_2_9" in src.name:
                        self.assertFalse(p.initial_state["at_a_8"])
                        self.assertEqual(p.initial_world_count, 12)
                    checked.append(src.name)
        self.assertEqual(len(checked), 20)
