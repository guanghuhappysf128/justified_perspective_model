"""Run the EFP-to-PLATO exporter and stock clingo incremental driver in one timed process."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from clingo.application import Application, clingo_main
from clingo.script import enable_python


def run_plato():
    exporter, theory, source, saved = (Path(arg).resolve() for arg in sys.argv[1:])
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([exporter, source, "-generate_asp"], cwd=folder, stdout=subprocess.DEVNULL, check=True)
        outputs = list((Path(folder) / "out/ASP_encoding").glob("*.lp"))
        if len(outputs) != 1:
            raise RuntimeError(f"expected one ASP translation, got {len(outputs)}")
        shutil.copyfile(outputs[0], saved)
        # An Application with no Python main override preserves #include <incmode>.
        # python -m clingo grounds only the base program, which skips all goal checks.
        enable_python()
        return clingo_main(Application(), [str(theory), str(saved), "--configuration=frumpy", "--outf=2"])


if __name__ == "__main__":
    sys.exit(run_plato())
