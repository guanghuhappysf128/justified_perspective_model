"""Check original EFP source exports against PLATO's independently archived benchmark facts."""

import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess
import tempfile

from compare import DEFAULT_DATA, digest, write_json


def facts(path):
    # The exporter emits one ground fact per line. Comments, ordering, duplicate facts
    # and formatting have no effect on a ground ASP instance.
    lines = (re.sub(r"\s+", "", line.split("%", 1)[0]) for line in path.read_text().splitlines())
    return {line for line in lines if line}


def normalize(term):
    # and/or are commutative and idempotent in the source belief language.
    start = term.find("(")
    if start < 0:
        return term
    name, inside = term[:start], term[start + 1:-1]
    parts, level, begin = [], 0, 0
    for i, char in enumerate(inside):
        if char == "(":
            level += 1
        elif char == ")":
            level -= 1
        elif char == "," and level == 0:
            parts.append(normalize(inside[begin:i]))
            begin = i + 1
    parts.append(normalize(inside[begin:]))
    if name in ("and", "or"):
        parts = sorted(set(parts))
        if len(parts) == 1:
            return parts[0]
    return f"{name}({','.join(parts)})"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = args.data.resolve()
    published = data / "alternate-runtime/PLATO/exp/ICLP20"
    rows = []
    for source in sorted((data / "efp-source").rglob("*.txt")):
        rel = source.relative_to(data / "efp-source")
        expected = published / rel.with_suffix(".lp")
        if rel.parts[0] == "Coin_In_The_Box":
            expected = published / "Coin_in_the_Box" / Path(*rel.parts[1:]).with_suffix(".lp")
        clauses = [s.strip() for s in re.sub(r"%[^\n]*", "", source.read_text()).split(";") if s.strip()]
        has_common = re.compile(r"\bC\s*\(").search
        record = dict(source=rel.as_posix(), sha256=digest(source), family=rel.parts[0],
                      common_goal_clauses=[s for s in clauses if s.startswith("goal ") and has_common(s)],
                      common_transition_clauses=[s for s in clauses if not s.startswith(("initially ", "goal "))
                                                 and has_common(s)],
                      common_initial_count=sum(bool(has_common(s)) for s in clauses if s.startswith("initially ")))
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run([data / "efp-runtime/efp.out", source, "-generate_asp"], cwd=tmp,
                                  capture_output=True, timeout=30)
            exports = list((Path(tmp) / "out/ASP_encoding").glob("*.lp"))
            if proc.returncode or len(exports) != 1:
                record["status"] = "export_failure"
            else:
                generated = facts(exports[0])
                record["goals"] = sorted(x for x in generated if x.startswith("goal("))
                record["status"] = "no_published_counterpart"
                if expected.is_file():
                    stock = facts(expected)
                    status = "identical_facts"
                    if stock != generated:
                        simplified = {normalize(x[:-1]) for x in stock}
                        result = {normalize(x[:-1]) for x in generated}
                        status = "logically_reordered" if simplified == result else "different_facts"
                    record.update(status=status,
                                  published=str(expected.relative_to(published)),
                                  missing_from_export=sorted(stock-generated),
                                  additional_in_export=sorted(generated-stock))
        rows.append(record)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.output, rows)
    for family in sorted({row["family"] for row in rows}):
        print(family, dict(Counter(row["status"] for row in rows if row["family"] == family)))


if __name__ == "__main__":
    main()
