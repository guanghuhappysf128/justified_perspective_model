"""Check the Assembly Line group guard and the native EFP output contract."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "jp"), str(ROOT)]
from tools.efp_comparison import assembly, compare
from search_algorithms.bfsdc import bfsdc


class NativeReplayTests(unittest.TestCase):
    def test_goal_reached_at_an_earlier_prefix_is_insufficient(self):
        with TemporaryDirectory() as directory:
            source = Path(directory) / "test.txt"
            source.write_text("action learn, forget;")
            output = "Well Done, Goal found after the execution of learn :)\n"
            case = {"source": str(source)}
            def replay(actions):
                with patch.object(compare, "run_process", return_value=({}, output)):
                    return compare.run("efp", case, source.parent, source, 1, 1, actions)["status"]
            self.assertEqual(replay(["learn"]), "valid")
            self.assertEqual(replay(["learn", "forget"]), "invalid")


class AssemblyTests(unittest.TestCase):
    @unittest.skipUnless((compare.DEFAULT_DATA / "efp-source").exists(), "provision the original EFP inputs")
    def test_private_sensing_does_not_enable_public_assembly(self):
        source = compare.DEFAULT_DATA / "efp-source/Assemble/Assemble_C/Assemble_C__pl_5.txt"
        def replay(names):
            return bfsdc([], "bfsdc").validating(names, assembly.load(source), 5, 1)
        senses = ["sense_a", "sense_b"]
        self.assertTrue(replay([*senses, "tell_a", "tell_b", "act_assemble"])["valid"])
        for actions in (["act_res"], ["tell_a"], [*senses, "act_assemble"],
                        [*senses, "tell_b", "act_assemble"]):
            self.assertFalse(replay(actions)["valid"])


if __name__ == "__main__":
    unittest.main()
