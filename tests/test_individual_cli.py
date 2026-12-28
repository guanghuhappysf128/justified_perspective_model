"""Check model dispatch through the installed scripts, outside the checkout."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class IndividualCLI(unittest.TestCase):
    def invoke(self, directory, *args, gossip=False, check=True):
        folder = ROOT / "benchmarks" / ("gossip4" if gossip else "coin")
        external = folder / ("gossip.py" if gossip else "coin.py")
        return subprocess.run(
            [sys.executable, "-B", ROOT / "jp/instance_runner.py",
             "-d", folder / "domain.pddl", "-p", folder / "problem_01.pddl",
             "-e", external, "-s", "bfsdc", "-t", "10", "-o", directory, *args],
            cwd=directory, text=True, capture_output=True, check=check, timeout=30)

    def test_search_and_replay_select_the_same_model(self):
        for args, model in [((), "revised"), (("--jp-model", "legacy"), "legacy")]:
            with self.subTest(model=model), tempfile.TemporaryDirectory() as directory:
                self.invoke(directory, *args)
                result = json.loads(next(Path(directory).glob("*.json")).read_text())
                self.assertEqual(result["jp_model"], model)
                self.assertTrue(result["solvable"])
                replay = self.invoke(directory, *args, "--plan_actions", ",".join(result["plan"]))
                self.assertIn("'jp_model': '" + model + "'", replay.stdout)
                self.assertIn("'running': 'SUCC'", replay.stdout)

    def test_nonliteral_observations(self):
        with tempfile.TemporaryDirectory() as directory:
            replay = self.invoke(directory, "--plan_actions", "", gossip=True)
            self.assertIn("'jp_model': 'legacy'", replay.stdout)
            rejected = self.invoke(directory, "--jp-model", "revised", "--plan_actions", "",
                                   gossip=True, check=False)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("Use --jp-model legacy", rejected.stderr)


if __name__ == "__main__":
    unittest.main()
