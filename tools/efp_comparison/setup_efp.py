"""Provision pinned native EFP and unmodified experiment inputs (Ubuntu 24.04 amd64).

Run with python3 tools/efp_comparison/setup_efp.py. The default destination is
the sibling results/ directory. No system installations or sudo are needed.
The network is only used to obtain pinned sources and build-tool packages.
The unprivileged build and planner processes have no network or home mount.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import shlex
import subprocess as sp
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor

EFP = "53faf4ae2e31c78eae9504e7ea5f8007d84ac486"
DEEP = "9690957984e7df9f86d500390a8a3c6cf01f7d4a"
EFP_DATA = "exp/pre_IJCAI2021/ICAPS20"
HASHES = {
    "efp-source": "d988d1036f4a20e2da6d41eb8fc78f7fc0b2acccd3db54e38590b2e632763971",
    "efp-deep-source": "9207e6c64f49a104064946fe6b332ec40ecc32e4d158766cad94cf8fe3140b00",
}
# The matching Ubuntu archive apt index lists these SHA-256 values. Extract the
# .debs privately instead of executing package scripts or installing globally.
PACKAGES = {
    "b/bubblewrap/bubblewrap_0.9.0-1ubuntu0.3_amd64.deb":
        "2461f1beee9cb04c8942739fe1a2b37e7b7c2a3d518f0779dc75f9245baa3094",
    "b/bison/bison_3.8.2+dfsg-1ubuntu0.24.04.1_amd64.deb":
        "9d75084d1293f68f3c1a2ee677dea5baa4e010bac2d4c455d8e23177e97aa353",
    "f/flex/flex_2.6.4-8.2build1_amd64.deb":
        "c5604f55827b50e3f568b4731b7799f86b147454c867be02bc141d9d8ce561ff",
}
DEEP_PATHS = [
    *(f"CC/CC_2_2_9/CC_2_2_9__pl_{n}.txt" for n in (3, 5, 6)),
    *(f"CoinBox_Rich/Coin_in_the_Box__pl_{n}.txt" for n in (6, 7, 10, 13, 15, 18, 21, 23)),
]
FLAGS = ["-std=c++14", "-O1", "-pthread", "-include", "cstdint",
         '-DBUILT_DATE="pinned-' + EFP[:12] + '"']
BWRAP_ARGS = [
    "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
    "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "LC_ALL", "C",
    "--setenv", "HOME", "/tmp", "--ro-bind", "/usr", "/usr",
    "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
    "--symlink", "usr/bin", "/bin", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git(repo, *args):
    return sp.check_output(["git", "-C", repo, *args])


def checkout(path, project, revision, dirs):
    path.mkdir(exist_ok=True)
    if not (path / ".git").exists():
        git(path, "init", "-q")
        git(path, "remote", "add", "origin", "https://github.com/FrancescoFabiano/" + project)
    remote = git(path, "remote", "get-url", "origin").decode().strip().removesuffix(".git")
    if remote != "https://github.com/FrancescoFabiano/" + project:
        raise ValueError(f"unexpected remote in {path}")
    if sp.run(["git", "-C", path, "cat-file", "-e", revision + "^{commit}"],
              stderr=sp.DEVNULL).returncode:
        git(path, "fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", revision)
    if git(path, "status", "--porcelain").strip():
        raise ValueError(f"refusing to use a modified source checkout: {path}")
    git(path, "sparse-checkout", "set", *dirs)
    git(path, "checkout", "--quiet", "--detach", revision)
    if git(path, "rev-parse", "HEAD").decode().strip() != revision:
        raise ValueError("commit verification failed")


def materialize(results, label, checkout_dir, revision, prefix, paths):
    files = {}
    dest = results / label
    for rel in sorted(paths):
        # Read the pinned object directly. Do not change line endings or text encoding.
        data = git(checkout_dir, "show", f"{revision}:{prefix}/{rel}")
        files[rel] = sha(data)
        target = dest / rel
        if target.exists() and sha(target.read_bytes()) != files[rel]:
            raise ValueError(f"refusing to overwrite modified input: {target}")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
    manifest = "".join(f"{digest}  {p}\n" for p, digest in files.items()).encode()
    actual = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
    if actual != set(files):
        raise ValueError(f"additional files under {dest}: {sorted(actual - set(files))}")
    if sha(manifest) != HASHES[label]:
        raise ValueError(f"pinned input set digest mismatch: {label}")
    (results / "efp-runtime" / f"{label}.sha256").write_bytes(manifest)


def dependencies(rt):
    for package, digest in PACKAGES.items():
        archive = rt / "packages" / Path(package).name
        archive.parent.mkdir(exist_ok=True)
        if not archive.exists():
            url = "https://archive.ubuntu.com/ubuntu/pool/main/" + package
            with urllib.request.urlopen(url, timeout=60) as response:
                data = response.read()
            if sha(data) != digest:
                raise ValueError(f"download hash mismatch: {package}")
            archive.write_bytes(data)
        if sha(archive.read_bytes()) != digest:
            raise ValueError(f"cached package hash mismatch: {archive}")
        sp.run(["dpkg-deb", "--extract", archive, rt / "deps"], check=True)


def build(rt, source, jobs):
    deps = rt / "deps"
    bwrap = deps / "usr/bin/bwrap"
    # Only mounted build outputs are writable. Work is discarded on exit.
    with tempfile.TemporaryDirectory(prefix="efp-native-") as tmp:
        work = Path(tmp)
        for sub in ("include", "src", "lib/bisimulation"):
            shutil.copytree(source / sub, work / sub)
        (work / "build").mkdir()
        base = [bwrap, *BWRAP_ARGS, "--ro-bind", deps, "/tools", "--bind", work,
                "/work", "--chdir", "/work", "--setenv", "BISON_PKGDATADIR",
                "/tools/usr/share/bison", "--"]
        def run(*cmd):
            sp.run([*base, *cmd], check=True)
        run("/tools/usr/bin/bison", "--defines=build/tok.h", "-o", "build/bison.cpp",
            "include/parse/lcp.y")
        run("/tools/usr/bin/flex", "--noyywrap", "-o", "build/lex.cpp", "include/parse/lcp.lex")
        # Compile exactly the translation units selected by upstream's OBJS.
        obs = re.findall(r"\$\(BUILD_DIR\)/([\w]+)\.o", (source / "Makefile").read_text().split("\n\n")[0])
        if len(obs) != 31 or len(set(obs)) != 31:
            raise ValueError(f"unexpected makefile object list: {obs}")
        sources = [p.relative_to(work) for p in work.rglob("*.cpp")
                   if not any(d in p.parts for d in ("old", "useless"))]
        def compile_one(name):
            matches = [str(p) for p in sources if p.stem == name]
            if len(matches) != 1:
                raise ValueError(f"{name}: expected unique compilation unit, found {matches}")
            run("g++", *FLAGS, "-c", matches[0], "-o", f"build/{name}.o")
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            list(pool.map(compile_one, obs))
        run("g++", *FLAGS, *(f"build/{n}.o" for n in obs), "-o", "build/efp.out")
        shutil.copy2(work / "build/efp.out", rt / "efp.out")
    version = sp.check_output(["g++", "--version"], text=True).splitlines()[0]
    (rt / "build-info.json").write_text(json.dumps({
        "EFP": EFP, "deep_inputs": DEEP, "compiler": version, "flags": FLAGS,
        "source_sets_sha256": HASHES, "package_sha256": PACKAGES,
        "executable_sha256": sha((rt / "efp.out").read_bytes()),
    }, indent=2) + "\n")
    wrapper = """#!/bin/sh
set -eu
[ "$#" -gt 0 ] || { echo 'usage: run-efp INSTANCE [EFP arguments]' >&2; exit 2; }
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
input=$(realpath -- "$1")
shift
exec "$dir/deps/usr/bin/bwrap" """ + shlex.join(BWRAP_ARGS) + (
        ' --ro-bind "$dir/efp.out" /efp --ro-bind "$input" /instance.txt'
        ' --chdir /tmp -- /efp /instance.txt "$@"\n')
    (rt / "run-efp").write_text(wrapper)
    (rt / "run-efp").chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path,
                        default=Path(__file__).resolve().parents[3] / "results")
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=4)
    parser.add_argument("--sources-only", action="store_true")
    args = parser.parse_args()
    results = args.results.resolve()
    rt = results / "efp-runtime"
    rt.mkdir(parents=True, exist_ok=True)
    src, deep = rt / "upstream", rt / "deep"
    checkout(src, "EFP", EFP, [EFP_DATA, "include", "src", "lib/bisimulation"])
    checkout(deep, "deep", DEEP, ["exp/all/CC", "exp/all/CoinBox_Rich"])
    files = git(src, "ls-tree", "-r", "--name-only", EFP + ":" + EFP_DATA).decode().splitlines()
    materialize(results, "efp-source", src, EFP, EFP_DATA, files)
    materialize(results, "efp-deep-source", deep, DEEP, "exp/all", DEEP_PATHS)
    print("Verified 104 original EFP inputs and 11 additional deep inputs.", flush=True)
    if not args.sources_only:
        dependencies(rt)
        build(rt, src, args.jobs)
        print(f"Native search and replay wrapper: {rt / 'run-efp'}")


if __name__ == "__main__":
    main()
