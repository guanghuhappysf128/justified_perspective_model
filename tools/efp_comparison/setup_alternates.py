"""Build the pinned Deep and PLATO comparison runtimes alongside EFP on Linux."""

import argparse
import os
from pathlib import Path
import subprocess
import sys
import venv

from compare import DEFAULT_DATA


DEEP = "9690957984e7df9f86d500390a8a3c6cf01f7d4a"
PLATO = "bf949ed20c3f54cc59f9bde046efb0ffbff01c95"
CLI11 = "a41ba814b3202aeb35f6ed36f0fde80402bf85cc"


def checkout(root, url, sha, sparse=()):
    if not root.exists():
        subprocess.run(["git", "init", "-q", root], check=True)
        git = ["git", "-C", root]
        subprocess.run([*git, "remote", "add", "origin", url], check=True)
        if sparse:
            subprocess.run([*git, "sparse-checkout", "set", *sparse], check=True)
        subprocess.run([*git, "fetch", "--filter=blob:none", "--depth=1", "origin", sha], check=True)
        subprocess.run([*git, "checkout", "-q", "--detach", sha], check=True)
    head = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if head != sha:
        raise ValueError(f"{root} is checked out at {head}, expected {sha}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=DEFAULT_DATA)
    p.add_argument("--jobs", type=int, default=2)
    args = p.parse_args()
    data = args.data.resolve()
    rt = data / "alternate-runtime"
    rt.mkdir(parents=True, exist_ok=True)
    if not (data / "efp-runtime/efp.out").is_file():
        sys.exit("Run setup_efp.py first to build the original input corpus and ASP exporter.")
    deep = rt / "deep"
    checkout(deep, "https://github.com/FrancescoFabiano/deep", DEEP, ("src", "lib"))
    subprocess.run(["git", "-C", deep, "submodule", "update", "--init", "--depth=1", "lib/CLI11"], check=True)
    checkout(deep / "lib/CLI11", "https://github.com/CLIUtils/CLI11", CLI11)
    checkout(rt / "PLATO", "https://github.com/a-burigana/PLATO", PLATO)
    deps = data / "efp-runtime/deps/usr"
    env = dict(os.environ, PATH=str(deps / "bin") + os.pathsep + os.environ["PATH"],
               BISON_PKGDATADIR=str(deps / "share/bison"))
    subprocess.run(["cmake", "-S", deep, "-B", rt / "deep-build", "-DCMAKE_BUILD_TYPE=Release",
                    "-DENABLE_NEURALNETS=OFF"], env=env, check=True)
    subprocess.run(["cmake", "--build", rt / "deep-build", "--parallel", str(args.jobs)], env=env, check=True)
    py = rt / "plato-env/bin/python"
    if not py.is_file():
        venv.EnvBuilder(with_pip=True).create(rt / "plato-env")
    subprocess.run([py, "-m", "pip", "install", "clingo==5.8.0", "cffi==2.1.1", "pycparser==3.12"], check=True)


if __name__ == "__main__":
    main()
