"""Breaks a project's code one small place at a time (a comparison, a
condition, a number, a returned value), and lists the breaks its tests do not
catch. A line only counts as tested where a test fails once it is wrong.

    python scripts/break_code.py aegis                         # this suite
    cd <project> && python <repo>/scripts/break_code.py app    # a generated one

Run from the project's root. The whole suite runs once, to learn which tests
reach which lines; then each break is held against the tests that reach it.
The project's files are never written to. The same seed makes the same breaks,
in code that has not changed since too, so a run before a change to the tests
compares with one after. It is advice: a missed break never fails it. One
"not settled" got past the tests asked about it, and more reach it than
``--budget`` had the time for.
"""

import argparse
import ast
import copy
import hashlib
import json
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

# What imports what is asked of a generated project's own reader of source.
TEMPLATE = Path(__file__).parents[1] / (
    "aegis/templates/copier-aegis-project/{{ project_slug }}"
)
sys.path.insert(0, str(TEMPLATE))

from app.core.source_index import (  # noqa: E402  # ty: ignore[unresolved-import]
    imports_of,
    module_name,
)

# How long the tests asked about one break may take together (``--budget``), by
# what they took in the first run; those that spend the largest share of
# themselves in its module come first. Past SECONDS it has them running for ever.
BUDGET = 40.0
SECONDS = 300
FLIPPED: dict[type[ast.AST], type[ast.AST]] = {
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
    ast.And: ast.Or,
    ast.Or: ast.And,
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}
# Loads the broken source as the module, by its own path: what reads the file
# still reads the real one.
SWAP = """
import os, sys
from importlib.machinery import SourceFileLoader
from importlib.util import spec_from_file_location

NAME, PATH, BROKEN = (os.environ[f"BREAK_{k}"] for k in ("NAME", "PATH", "SOURCE"))


class Broken(SourceFileLoader):
    def get_code(self, fullname):
        with open(BROKEN, encoding="utf-8") as file:
            return compile(file.read(), PATH, "exec", dont_inherit=True)


class Swap:
    def find_spec(self, name, path=None, target=None):
        if name == NAME:
            return spec_from_file_location(name, PATH, loader=Broken(name, PATH))


sys.meta_path.insert(0, Swap())
"""


@dataclass
class Break:
    path: str
    line: int
    code: str
    broken: str
    # The lines whose run reaches it, and whether that is when it is called,
    # not on import; where in the file's bytes it goes.
    lines: range
    called: bool
    span: slice
    rank: str
    outcome: str = ""
    tests: int = 0

    def source(self, root: Path) -> bytes:
        """The module's, with this in it."""
        raw = (root / self.path).read_bytes()
        return raw[: self.span.start] + self.broken.encode() + raw[self.span.stop :]


def _broken(node: ast.AST) -> ast.AST | None:
    """The node, wrong; None where there is nothing to get wrong."""
    wrong = cast(Any, copy.copy(node))
    match node:
        case ast.Compare(ops=[op, *rest]) if type(op) in FLIPPED:
            wrong.ops = [FLIPPED[type(op)](), *rest]
        case ast.BoolOp(op=op) | ast.BinOp(op=op) if type(op) in FLIPPED:
            wrong.op = FLIPPED[type(op)]()
        case ast.Constant(value=int() | float() as value) if not isinstance(
            value, bool
        ):
            wrong.value = value + 1
        case ast.Return(value=ast.expr() as value) if ast.unparse(value) != "None":
            wrong.value = ast.Constant(None)
        case _:
            return None
    return wrong


def _nodes(tree: ast.Module) -> Iterator[tuple[ast.AST, range, bool]]:
    """Every node that can be broken, the lines of the statement it is in (for
    one with a body, those of its header), and whether a function's body holds
    it. Not in an f-string, whose parts have no place of their own before
    Python 3.12, nor in an annotation."""

    def walk(
        node: ast.AST, lines: range, called: bool
    ) -> Iterator[tuple[ast.AST, range, bool]]:
        if isinstance(node, ast.JoinedStr):
            return
        if isinstance(node, ast.stmt):
            body = getattr(node, "body", None)
            last = body[0].lineno - 1 if body else node.end_lineno or node.lineno
            lines = range(node.lineno, max(last, node.lineno) + 1)
        yield node, lines, called
        function = isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        for name, value in ast.iter_fields(node):
            if name in ("annotation", "returns"):
                continue
            inside = called or (function and name == "body")
            for child in value if isinstance(value, list) else [value]:
                if isinstance(child, ast.AST):
                    yield from walk(child, lines, inside)

    yield from walk(tree, range(0), False)


def _conditions(tree: ast.Module) -> set[int]:
    """The tests of its ``if``s that are no comparison: negated, as theirs
    are flipped."""
    tests = (n.test for n in ast.walk(tree) if isinstance(n, ast.If | ast.IfExp))
    return {id(t) for t in tests if not isinstance(t, ast.Compare | ast.BoolOp)}


def breaks(path: str, source: str, seed: int) -> Iterator[Break]:
    """Every way to break ``source``."""
    tree = ast.parse(source)
    starts = [0]
    for text in source.encode().splitlines(keepends=True):
        starts.append(starts[-1] + len(text))
    negated, seen = _conditions(tree), Counter[str]()
    for node, lines, called in _nodes(tree):
        if not isinstance(node, ast.expr | ast.stmt):
            continue
        if (wrong := _broken(node)) is None and id(node) not in negated:
            continue
        code = ast.unparse(node)
        said = ast.unparse(wrong) if wrong is not None else f"not ({code})"
        start = starts[node.lineno - 1] + node.col_offset
        stop = starts[(node.end_lineno or 0) - 1] + (node.end_col_offset or 0)
        seen[f"{code} {said}"] += 1
        key = f"{seed} {path} {code} {said} {seen[f'{code} {said}']}"
        rank = hashlib.sha256(key.encode()).hexdigest()
        yield Break(
            path, node.lineno, code, said, lines, called, slice(start, stop), rank
        )


def _lines(numbits: bytes) -> set[int]:
    """The lines of one of coverage's packed sets."""
    return {
        8 * i + n for i, byte in enumerate(numbits) for n in range(8) if byte >> n & 1
    }


class Reach:
    """Which tests run which lines, from coverage's data; ``took``, the
    seconds of the slow ones."""

    def __init__(
        self, data: Path, root: Path, failing: set[str], took: dict[str, float]
    ) -> None:
        self.by_line: dict[str, dict[int, set[str]]] = {}
        self.inside: dict[str, Counter[str]] = defaultdict(Counter)
        self.all: Counter[str] = Counter()
        self.took = took
        rows = sqlite3.connect(data).execute(
            "select file.path, context.context, line_bits.numbits from line_bits"
            " join file on file.id = file_id join context on context.id = context_id"
        )
        for file, context, numbits in rows:
            test = _alone(context.rpartition("|")[0])
            if not test or test in failing:
                continue
            path = os.path.relpath(file, root)
            lines = _lines(numbits)
            by_line = self.by_line.setdefault(path, defaultdict(set))
            for line in lines:
                by_line[line].add(test)
            self.inside[path][test] += len(lines)
            self.all[test] += len(lines)

    def tests(
        self, each: Break, importers: dict[str, list[str]], budget: float
    ) -> tuple[list[str], bool]:
        """Those that reach it, as many as ``budget`` allows, and whether that
        is all of them. What runs on import (a constant, a field) is reached
        by every test that runs the module, or, where it has nothing to run,
        those that import it."""
        by_line = self.by_line.get(each.path, {})
        tests = set().union(*(by_line.get(n, ()) for n in each.lines))
        near = self.inside[each.path]
        if not tests and not each.called:
            if not near:
                near = sum((self.inside[p] for p in importers[each.path]), Counter())
            tests = set(near)
        kept, left = [], budget
        for test in sorted(tests, key=lambda t: (-near[t] / self.all[t], t)):
            left -= self.took.get(test, 0.05)
            if left >= 0 or not kept:
                kept.append(test)
        return kept, len(kept) == len(tests)


def _importers(files: list[str]) -> dict[str, list[str]]:
    """The modules that import each, by its path."""
    paths = {module_name(p): p for p in files}
    found: dict[str, list[str]] = defaultdict(list)
    for path in files:
        for name in imports_of(Path.cwd(), path) & paths.keys():
            found[paths[name]].append(path)
    return found


@dataclass
class Suite:
    command: list[str]
    root: Path
    scratch: Path
    # The tests that fail with nothing broken, and those seen to pass.
    out: set[str] = field(default_factory=set)
    passed: set[str] = field(default_factory=set)

    def reach(self, package: str) -> Reach:
        """The whole suite, run once, with the tests of each line kept."""
        data = self.scratch / "coverage"
        options = [f"--cov={package}", "--cov-context=test", "--cov-report="]
        options += ["-n", "logical", "--dist", "loadgroup"]
        done = subprocess.run(
            [*self.command, "-q", "-rfE", "--durations=0", *options],
            cwd=self.root,
            # The tracer Python 3.14 defaults to tells of a line only once, so
            # only the first test to run it would be known.
            env=os.environ | {"COVERAGE_FILE": str(data), "COVERAGE_CORE": "ctrace"},
            capture_output=True,
            text=True,
        )
        if not data.exists():
            raise SystemExit(
                f"The tests did not run:\n{done.stdout[-2000:]}{done.stderr}"
            )
        self._leave_out([_alone(test) for test in _failed(done.stdout)])
        took: dict[str, float] = defaultdict(float)
        for seconds, test in re.findall(
            r"^([\d.]+)s (?:call|setup|teardown) +(.+)$", done.stdout, re.M
        ):
            took[_alone(test)] += float(seconds)
        return Reach(data, self.root, self.out, took)

    def outcome(self, number: int, each: Break, tests: list[str], every: bool) -> str:
        """What came of it. A test that fails the same with nothing broken has
        caught nothing: the rest are asked again without it."""
        broken, whole = self.scratch / f"{number}.py", self.root / each.path
        broken.write_bytes(each.source(self.root))
        while tests := [t for t in tests if t not in self.out]:
            failed = self._fails(each.path, broken, tests)
            if failed is None:
                return "missed" if every else "not settled"
            if failed and self.passed.issuperset(failed):
                return "caught"
            still = self._fails(each.path, whole, failed or tests)
            if still is None:
                self.passed.update(failed)
                return "caught"
            self._leave_out(still or failed or tests)
        return "not reached"

    def _fails(self, path: str, source: Path, tests: list[str]) -> list[str] | None:
        """The first of ``tests`` to fail with ``source`` as the module at
        ``path``; none named where they did not get that far (it cannot be
        imported, it never ends). None when they pass."""
        env = os.environ | {
            "PYTHONPATH": os.pathsep.join([str(self.scratch), str(self.root)]),
            "PYTHONDONTWRITEBYTECODE": "1",
            "BREAK_NAME": module_name(path),
            "BREAK_PATH": str(self.root / path),
            "BREAK_SOURCE": str(source),
        }
        options = ["-x", "-q", "-rfE", "-o", "addopts=", "-p", "no:cacheprovider"]
        process = subprocess.Popen(
            [*self.command, *options, "-p", "_swap", *tests],
            cwd=self.root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        try:
            said, _ = process.communicate(timeout=SECONDS)
        except subprocess.TimeoutExpired:
            # Asked to stop, ``uv run`` stops the tests it started; killed, as
            # ``subprocess.run`` would, it leaves them running.
            process.terminate()
            process.communicate()
            return []
        if not process.returncode:
            return None
        return [t for t in _failed(said) if t in tests]

    def _leave_out(self, tests: list[str]) -> None:
        for test in sorted({*tests} - self.out):
            print(f"left out, it fails with nothing broken: {test}", file=sys.stderr)
        self.out.update(tests)


def _alone(test: str) -> str:
    """Its name without its ``xdist_group``, which only a parallel run adds."""
    return re.sub(r"@[^\[\]@]*$", "", test)


def _failed(output: str) -> list[str]:
    """The tests pytest's summary (``-rfE``) says failed."""
    return re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", output, re.M)


def _files(package: str) -> list[str]:
    """Its modules; a template's folder, named in braces, holds none."""
    found = sorted(str(p) for p in Path(package).rglob("*.py"))
    return [p for p in found if "{{" not in p]


def _report(made: list[Break]) -> None:
    for each in sorted(made, key=lambda b: (b.path, b.line)):
        if each.outcome != "caught":
            code, broken = (t.splitlines()[0] for t in (each.code, each.broken))
            print(f"{each.path}:{each.line}: {code} -> {broken} ({each.outcome})")
    areas: dict[str, Counter[str]] = defaultdict(Counter)
    for each in made:
        areas["/".join(Path(each.path).parent.parts[:3])][each.outcome] += 1
    print()
    for area, said in sorted(areas.items()):
        print(f"{said['caught']:>5} of {said.total():<5} {area}")
    total = Counter(b.outcome for b in made)
    print(
        f"{total['caught']} of {len(made)} breaks caught, {total['missed']} missed, "
        f"{total['not settled']} not settled, "
        f"{total['not reached']} in code no test reaches"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("package", help="the package to break: aegis, or app")
    parser.add_argument("--only", nargs="*", default=[""], help="paths to keep to")
    parser.add_argument("--count", type=int, default=400, help="how many breaks")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument(
        "--budget", type=float, default=BUDGET, help="seconds of tests for each break"
    )
    parser.add_argument("--json", help="write every break and what came of it here")
    parser.add_argument(
        "--pytest", default="uv run --with pytest-cov pytest", help="how to run it"
    )
    asked = parser.parse_args()
    # A broken ``os.kill(pid, 0)`` hangs up what it asked about: this, it may be.
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    root, files = Path.cwd(), _files(asked.package)
    every = [
        each
        for path in files
        if path.startswith(tuple(asked.only))
        for each in breaks(path, Path(path).read_text(), asked.seed)
    ]
    made = sorted(every, key=lambda b: b.rank)[: asked.count]
    with tempfile.TemporaryDirectory() as scratch:
        suite = Suite(shlex.split(asked.pytest), root, Path(scratch))
        (suite.scratch / "_swap.py").write_text(SWAP)
        reach = suite.reach(asked.package)
        importers = _importers(files)
        jobs = [(each, *reach.tests(each, importers, asked.budget)) for each in made]
        with ThreadPoolExecutor(max(1, (os.cpu_count() or 2) // 2)) as pool:
            outcomes = pool.map(lambda n: suite.outcome(n, *jobs[n]), range(len(jobs)))
            for (each, tests, _), outcome in zip(jobs, outcomes, strict=False):
                each.outcome, each.tests = outcome, len(tests)
    if asked.json:
        kept = ("path", "line", "code", "broken", "outcome", "tests")
        rows = [{k: getattr(b, k) for k in kept} for b in made]
        Path(asked.json).write_text(json.dumps(rows, indent=1))
    _report(made)


if __name__ == "__main__":
    main()
