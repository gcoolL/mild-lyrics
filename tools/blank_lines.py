"""The code's blank-line style, applied or checked. Only blank lines are added,
and a file is written only if its syntax tree is unchanged.

    python tools/blank_lines.py mild-lyrics editor          # put them in
    python tools/blank_lines.py --check mild-lyrics editor  # list files that need it

The rules (docs/style.md has examples):

- a blank line after every if/for/while/with/try/def block, before what follows it;
- assignments stand in groups of their own, a blank line on both sides;
- imports inside a function are a group of their own too;
- two blank lines around a top-level def or class, one around a method.

A docstring keeps its first statement directly under it, and a comment belongs to
the statement below it.
"""

from __future__ import annotations

import argparse
import ast
import pathlib
import sys

BLOCKS = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try,
          ast.TryStar, ast.Match)
DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def kind(node: ast.stmt) -> str:
    """What a statement is, as far as spacing goes."""
    if isinstance(node, DEFS):
        return "def"

    if isinstance(node, BLOCKS):
        return "block"

    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return "import"

    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        return "assignment"

    return "other"


def _is_docstring(node: ast.stmt) -> bool:
    return (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str))


def wanted(above: ast.stmt, below: ast.stmt, *, top: bool, first: bool) -> int:
    """How many blank lines belong between two neighbours in one body."""
    a, b = kind(above), kind(below)

    if "def" in (a, b):
        return 2 if top else 1

    if first and _is_docstring(above):
        return 1 if top else 0

    if a == "block":
        return 1

    if a != b and ("assignment" in (a, b) or "import" in (a, b)):
        return 1

    return 0


def _start(node: ast.stmt) -> int:
    """Its first line, decorators included."""
    return min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])


def _bodies(tree: ast.Module):
    """Every list of statements that follow one another, with whether it is the module's own."""
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            body = getattr(node, field, None)

            if isinstance(body, list) and len(body) > 1 and isinstance(body[0], ast.stmt):
                yield body, node is tree


def _insertions(source: str) -> dict[int, int]:
    """{line index: blank lines to add before it}, from the source's own layout."""
    lines = source.split("\n")
    out: dict[int, int] = {}

    for body, top in _bodies(ast.parse(source)):
        for i, (above, below) in enumerate(zip(body, body[1:])):
            need = wanted(above, below, top=top, first=i == 0)
            end, start = above.end_lineno, _start(below) - 1      # both as indexes past / at

            if not need or end > start:         # end > start: "a; b" on one line
                continue

            at, have = _gap(lines, end, start, below.col_offset)

            if have < need:
                out[at] = max(out.get(at, 0), need - have)

    return out


def _gap(lines: list[str], end: int, start: int, indent: int) -> tuple[int, int]:
    """Where blank lines go between two statements, and how many are there already.

    Comments indented past the lower statement close the block above; the rest
    belong to the statement below, so the blank lines go over them."""
    at = end

    for i in range(end, start):
        text = lines[i]

        if text.strip() and len(text) - len(text.lstrip()) > indent:
            at = i + 1

    longest = run = 0

    for i in range(at, start):
        run = 0 if lines[i].strip() else run + 1
        longest = max(longest, run)

    return at, longest


def tidy(source: str) -> str:
    """`source` with its blank lines put in."""
    adds = _insertions(source)
    out: list[str] = []

    for i, line in enumerate(source.split("\n")):
        out.extend([""] * adds.get(i, 0))
        out.append(line)

    made = "\n".join(out)

    if ast.dump(ast.parse(made)) != ast.dump(ast.parse(source)):
        raise ValueError("the syntax tree changed")

    return made


def files(paths: list[str]) -> list[pathlib.Path]:
    out: list[pathlib.Path] = []

    for name in paths:
        p = pathlib.Path(name)

        out += sorted(p.rglob("*.py")) if p.is_dir() else [p]

    return [p for p in out if "__pycache__" not in p.parts]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)

    ap.add_argument("paths", nargs="+")
    ap.add_argument("--check", action="store_true", help="change nothing; exit 1 if a file needs it")
    ap.add_argument("--skip", action="append", default=[], help="a file name to leave alone")

    a = ap.parse_args()
    stale = 0

    for path in files(a.paths):
        if path.name in a.skip:
            continue

        source = path.read_text(encoding="utf-8")
        made = tidy(source)

        if made == source:
            continue

        stale += 1
        print(f"{'needs' if a.check else 'tidied'}  {path}")
        if not a.check:
            path.write_text(made, encoding="utf-8")

    return 1 if a.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
