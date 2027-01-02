"""Functions written twice: the same code as another's, whatever its names.
It is advice, and never fails a change: each thing has one home, so that
changing it cannot miss a second copy.

    python scripts/copied_functions.py                  # every one
    python scripts/copied_functions.py --since HEAD^1   # those a change adds

Run from the repository's root. Under GitHub Actions each is a warning on
its line of the pull request. Code that does the same in its own way is the
``dry`` skill's to find.
"""

import argparse
import ast
from collections import Counter, defaultdict
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from advice import changed, finding, git  # ty: ignore[unresolved-import]
from app.core.source_functions import (  # ty: ignore[unresolved-import]
    statements,
)
from template_text import without_jinja  # ty: ignore[unresolved-import]

UNDER = ("aegis", "scripts", "tests")
# Copies by design: written by ``make parts``, lists of text, and migrations,
# which are never edited once they have run.
SKIPPED = {"stack_menu", "locales", "versions"}
# Parts of the code (an operator, a name, a call) under which two functions are
# alike by chance: a one-line getter is no copy of another.
SMALLEST = 20


class Function(NamedTuple):
    path: str
    line: int
    name: str
    code: str


def _names(function: ast.AST) -> set[str]:
    """What it names itself: its arguments, and what it assigns."""
    return {
        node.arg if isinstance(node, ast.arg) else node.id
        for node in ast.walk(function)
        if isinstance(node, ast.arg)
        or (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store))
    }


def _code(function: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    """Its body with its own names numbered, so that a renamed copy reads the
    same; None where there is too little of it to be a copy."""
    own, numbered, size = _names(function), {}, 0

    def read(part: object) -> str:
        nonlocal size
        if isinstance(part, list):
            return f"[{','.join(map(read, part))}]"
        if not isinstance(part, ast.AST):
            return repr(part)
        size += 1
        if isinstance(part, ast.Name) and part.id in own:
            return f"_{numbered.setdefault(part.id, len(numbered))}"
        fields = (read(value) for key, value in ast.iter_fields(part) if key != "ctx")
        return f"{type(part).__name__}({','.join(fields)})"

    code = read(statements(function))
    return code if size >= SMALLEST else None


def _functions(path: str, text: str) -> Iterator[Function]:
    source = without_jinja(text) if path.endswith(".jinja") else text
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
            code := _code(node)
        ):
            yield Function(path, node.lineno, node.name, code)


def _is_read(path: str) -> bool:
    return path.endswith((".py", ".py.jinja")) and not SKIPPED & {*Path(path).parts}


def _here() -> tuple[list[Function], list[str]]:
    """Every function there is, and the files that could not be read."""
    found, unread = [], []
    for path in filter(_is_read, (git("ls-files", "-z", *UNDER) or "").split("\0")):
        if not Path(path).exists():
            continue
        try:
            found += _functions(path, Path(path).read_text())
        except SyntaxError:
            unread.append(path)
    return found, unread


def _before(since: str, paths: set[str]) -> list[Function]:
    """What was in ``paths`` before the change."""
    found: list[Function] = []
    for path in filter(_is_read, paths):
        try:
            found += _functions(path, git("show", f"{since}:{path}") or "")
        except SyntaxError:
            continue  # said already, where it still cannot be read
    return found


def _copies(here: list[Function]) -> dict[str, list[Function]]:
    """Those written in more than one place, by their code. Two of a name in
    one file are either side of a template's condition, and count as one."""
    alike: dict[str, dict[tuple[str, str], Function]] = defaultdict(dict)
    for function in here:
        alike[function.code].setdefault((function.path, function.name), function)
    return {code: [*each.values()] for code, each in alike.items() if len(each) > 1}


def _new(
    copies: dict[str, list[Function]], since: str, touched: set[str]
) -> Iterator[tuple[Function, Function]]:
    """Each copy a change adds, and one it is a copy of. One that only moved
    is not new, so they are counted; the ones in their old place are not it."""
    before = _before(since, touched)
    there = {(function.path, function.name, function.code) for function in before}
    counted = Counter(code for _, _, code in there)
    for code, each in copies.items():
        here = [function for function in each if function.path in touched]
        here.sort(key=lambda f: (f.path, f.name, f.code) in there)
        new = here[: max(len(here) - counted[code], 0)]
        for function in new:
            others = (other for other in each if other is not function)
            yield function, min(others, key=new.__contains__)


def main() -> None:
    parser = argparse.ArgumentParser(description="List the functions written twice.")
    parser.add_argument("--since", help="only those added since this commit")
    since = parser.parse_args().since
    here, unread = _here()
    copies = _copies(here)
    if since:
        touched = set(changed(since, *UNDER))
        found = list(_new(copies, since, touched))
        unread = [path for path in unread if path in touched]
    else:
        found = [(each[0], each[1]) for each in copies.values()]
    for copy, first in found:
        said = (
            f"`{copy.name}` is the same code as `{first.name}` "
            f"({first.path}:{first.line})"
        )
        print(finding(copy.path, copy.line, "Written twice", said))
    for path in unread:
        print(f"not read: {path}")
    print(f"{len(found)} copied function" + ("" if len(found) == 1 else "s"))


if __name__ == "__main__":
    main()
