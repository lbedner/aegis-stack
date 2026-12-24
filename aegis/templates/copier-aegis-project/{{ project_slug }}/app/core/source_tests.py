"""What a test file's source says of its tests, read with ``ast``: each one
(``Case``), and where it is weak (``Weak``): it repeats another, or passes
whether or not the code works. The Test pattern (``app.services.system.testing_patterns``) reads its rules from
these. Standard library only: Aegis's own suite is read by it too, with no
app to import (``scripts/weak_tests.py`` there).

Shallow on purpose: a check made by a helper, or a mock handed in by a
fixture, is not followed. A test is weak only where its own lines say so.
"""

import ast
import builtins
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from typing import NamedTuple

from app.core.source_functions import called, span, statements

Func = ast.FunctionDef | ast.AsyncFunctionDef
# The files pytest reads for tests.
TEST_FILES = "test_*.py"
# As many tests differing only in their values as make a table.
TABLE = 3
# How an action went, by the name its result says it under, and the
# results that mean it worked.
OUTCOMES = {
    "status_code": range(200, 400),
    "returncode": range(1),
    "exit_code": range(1),
    "success": (True,),
}
# What an assert may call and still only look at what it was given.
LOOKS = frozenset(vars(builtins)) | frozenset(
    "approx count endswith get index items json keys lower split "
    "startswith strip upper values".split()
)
MOCKS = frozenset({"AsyncMock", "MagicMock", "Mock"})


class Weak(StrEnum):
    """What makes a test weak: the key of the rule that says why."""

    REPEATS = "one-call"
    ONE_TABLE = "one-table"
    ECHO = "not-an-echo"
    EITHER_WAY = "one-outcome"
    ANY_WORD = "one-wording"
    NAMES_ITSELF = "not-its-own-name"
    MOCKS_REDIS = "shared-redis"


class Advice(NamedTuple):
    """What a weakness is told as: the rule, what a test that breaks it
    does, why it is one, and what to do."""

    title: str
    fault: str
    why: str
    action: str


ADVICE = {
    Weak.EITHER_WAY: Advice(
        "Holds the code to one outcome",
        "Passes on success or failure",
        "A test that takes success or failure, or that only checks once the "
        "call has worked, passes when the feature is broken.",
        "Set up the case that should work, and assert that it did",
    ),
    Weak.REPEATS: Advice(
        "One call, one test",
        "Makes the same call as another test",
        "Tests with the same setup and the same call, their asserts split "
        "between them, run the same code again to look at another field.",
        "Put their asserts in one test that makes the call",
    ),
    Weak.ONE_TABLE: Advice(
        "The same test on other values is a table",
        "Differs from other tests only in its values",
        "Three or more tests that differ only in their values are one test. "
        "As rows, the next case is a line and a gap in them shows.",
        "Make them the rows of one pytest.mark.parametrize",
    ),
    Weak.ECHO: Advice(
        "Checks what the code worked out",
        "Reads back what it was given",
        "Building an object and reading back what it was built with tests "
        "the library that made the class, not this project.",
        "Assert a default, a rule or a refusal of the class, or delete it",
    ),
    Weak.ANY_WORD: Advice(
        "Holds a message to one wording",
        "Accepts any of several words",
        "Any of several words being there is close to no check: one of them "
        "is often in the output whatever happened.",
        "Assert the one text this case should produce",
    ),
    Weak.NAMES_ITSELF: Advice(
        "A constant is not its own test",
        "Repeats a constant's value",
        "Typing a constant's value again fails when someone changes it on "
        "purpose and at no other time. A value others depend on (a stored "
        "row, a public name) is worth holding: leave that one be.",
        "Test what reads the constant, or delete it",
    ),
    Weak.MOCKS_REDIS: Advice(
        "Uses the shared fake Redis",
        "Mocks Redis",
        "A mock takes any call, so the test holds the calls made, not what "
        "Redis would hold after them. The fake keeps the data.",
        "Use FakeRedis (tests/_fake_redis.py) and assert what it holds",
    ),
}


@dataclass
class Case:
    """One test: a function pytest collects, at a module's top level or in
    a class (``TestStore.test_put``). Or a class with a ``base`` to follow
    for the tests it is handed (``testing_patterns``)."""

    name: str
    start: int  # its first decorator's line, or its own
    line: int  # its ``def``'s
    end: int
    statements: int = 0  # in its body, a docstring not counted
    documented: bool = False
    parametrized: bool = False
    base: str = ""  # the class that hands it on
    weak: list[tuple[Weak, int]] = field(default_factory=list)


def cases(source: str) -> list[Case]:
    """Every test in ``source``, in order."""
    tree = ast.parse(source)
    found = []
    for scope, prefix in _scopes(tree):
        if isinstance(scope, ast.ClassDef) and scope.bases:
            start, end = span(scope)
            base = ast.unparse(scope.bases[0])
            found.append(Case(scope.name, start, scope.lineno, end, base=base))
        read = [(_case(f, prefix), f) for f in scope.body if _collected(f)]
        for case, func in read:
            case.weak += _alone(func)
        _repeats(read, Weak.REPEATS, least=2)
        for _, func in read:  # last: it takes the values out of the tree
            _blank(func)
        _repeats(read, Weak.ONE_TABLE, least=TABLE)
        found += [case for case, _ in read]
    return found


def _scopes(tree: ast.Module) -> Iterator[tuple[ast.Module | ast.ClassDef, str]]:
    yield tree, ""
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            yield node, f"{node.name}."


def is_test(name: str) -> bool:
    """Whether pytest runs a function called ``name``."""
    return name.startswith("test")


def _collected(node: ast.stmt) -> bool:
    return isinstance(node, Func) and is_test(node.name)


def _case(func: Func, prefix: str) -> Case:
    marks = [d.func for d in func.decorator_list if isinstance(d, ast.Call)]
    start, end = span(func)
    return Case(
        name=f"{prefix}{func.name}",
        start=start,
        line=func.lineno,
        end=end,
        statements=len(statements(func)),
        documented=ast.get_docstring(func) is not None,
        parametrized="parametrize" in map(called, marks),
    )


def _alone(func: Func) -> list[tuple[Weak, int]]:
    """Where ``func``, whatever its neighbours, is weak."""
    nodes = list(ast.walk(func))
    asserts = [n for n in nodes if isinstance(n, ast.Assert)]
    found = {(Weak.ANY_WORD, a.lineno) for a in asserts if _any_word(a.test)}
    either = [a.lineno for a in asserts if _either_way(a.test)] + [
        inner.lineno
        for branch in nodes
        if isinstance(branch, ast.If) and any(map(_outcome, ast.walk(branch.test)))
        for inner in ast.walk(branch)
        if isinstance(inner, ast.Assert)
    ]
    if either:  # its first place says it: the rest follow from the one if
        found.add((Weak.EITHER_WAY, min(either)))
    found |= {(Weak.MOCKS_REDIS, line) for line in _mocked_redis(nodes)}
    if _echoes(func):
        found.add((Weak.ECHO, func.lineno))
    if _names_itself(func):
        found.add((Weak.NAMES_ITSELF, func.lineno))
    return sorted(found, key=lambda at: at[1])


# Repeats: the same test but for its asserts, or but for its values --------


def _repeats(read: list[tuple[Case, Func]], weak: Weak, least: int) -> None:
    """Each of ``least`` or more tests that share a shape is ``weak``, so
    the one a change adds is always among them. One that repeats another
    is no row of a table too."""
    alike: dict[str, list[Case]] = {}
    for case, func in read:
        repeated = any(kind is Weak.REPEATS for kind, _ in case.weak)
        shape = None if repeated else _shape(func, weak)
        if shape is not None:
            alike.setdefault(shape, []).append(case)
    for same in alike.values():
        for case in same if len(same) >= least else []:
            case.weak.append((weak, case.line))


def _shape(func: Func, weak: Weak) -> str | None:
    """What makes ``func`` the same test as another: what it is handed and
    does; for ``REPEATS`` its asserts aside, where they only look at the
    result. None where it does nothing to repeat."""
    body = statements(func)
    if weak is Weak.REPEATS:
        asserts = [s for s in body if isinstance(s, ast.Assert)]
        body = [s for s in body if not isinstance(s, ast.Assert)]
        if not asserts or not all(map(_only_looks, asserts)):
            return None
        if any(isinstance(n, ast.Assert) for s in body for n in ast.walk(s)):
            return None
    if not any(isinstance(n, ast.Call) for s in body for n in ast.walk(s)):
        return None
    return "\n".join(map(ast.dump, [*func.decorator_list, func.args, *body]))


def _only_looks(node: ast.Assert) -> bool:
    calls = (n for n in ast.walk(node) if isinstance(n, ast.Call))
    return all(called(call.func) in LOOKS for call in calls)


def _blank(func: Func) -> None:
    """``func`` with its values taken out: two that differ only in them
    are then the same."""
    for node in (n for s in statements(func) for n in ast.walk(s)):
        if isinstance(node, ast.List | ast.Tuple | ast.Set) and _constants(node):
            node.elts = []
        elif isinstance(node, ast.Constant):
            node.value = node.kind = None


# Passes whether or not the code works ------------------------------------


def _sides(test: ast.expr, *ops: type[ast.cmpop]) -> tuple[ast.expr, ast.expr] | None:
    """What ``test`` compares, where it is one comparison by one of ``ops``."""
    if not isinstance(test, ast.Compare) or len(test.ops) != 1:
        return None
    return (test.left, test.comparators[0]) if isinstance(test.ops[0], ops) else None


def _outcome(node: ast.AST) -> str | None:
    """The outcome ``node`` reads off a result (``done.returncode``)."""
    named = isinstance(node, ast.Attribute) and node.attr in OUTCOMES
    return node.attr if named else None


def _either_way(test: ast.expr) -> bool:
    """An outcome held to be a success or a failure, or a success only
    unless something else is so."""
    if isinstance(test, ast.BoolOp):
        worked = {_succeeded(value) for value in test.values}
        return isinstance(test.op, ast.Or) and len(worked) == 2
    sides = _sides(test, ast.In)
    outcome = _outcome(sides[0]) if sides else None
    if sides is None or outcome is None:
        return False
    return len({value in OUTCOMES[outcome] for value in _constants(sides[1])}) == 2


def _succeeded(test: ast.expr) -> bool:
    if sides := _sides(test, ast.Eq):
        outcome, said = _outcome(sides[0]), _constants(sides[1])
        return outcome is not None and any(v in OUTCOMES[outcome] for v in said)
    return _outcome(test) == "success"


def _any_word(test: ast.expr) -> bool:
    """One of several texts is in the output: ``"a" in out or "b" in out``,
    ``any(word in out for word in ["a", "b"])``. One text in either of two
    outputs is one wording."""
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        words = {_word(value) for value in test.values}
        return None not in words and len(words) > 1
    made = test.args[0] if isinstance(test, ast.Call) and test.args else None
    if not isinstance(made, ast.GeneratorExp) or called(test.func) != "any":
        return False
    sides, each = _sides(made.elt, ast.In), made.generators[0]
    named = sides is not None and _dotted(sides[0]) == _dotted(each.target)
    return named and len(_constants(each.iter)) > 1


def _word(test: ast.expr) -> str | None:
    """The text ``test`` looks for: ``"added" in out``."""
    sides = _sides(test, ast.In)
    word = sides[0].value if sides and isinstance(sides[0], ast.Constant) else None
    return word if isinstance(word, str) else None


def _echoes(func: Func) -> bool:
    """Only builds an object and reads back what it was built with."""
    given: set[tuple[str, str | None, str]] = set()
    asserts = []
    for node in statements(func):
        if isinstance(node, ast.Assert):
            asserts.append(node.test)
        elif isinstance(node, ast.Assign) and _built(node.value):
            made = _dotted(node.targets[0])
            given |= {(made, k.arg, ast.dump(k.value)) for k in node.value.keywords}
        elif not isinstance(node, ast.Import | ast.ImportFrom):
            return False

    def read_back(test: ast.expr) -> bool:
        sides = _sides(test, ast.Eq, ast.Is)
        if sides is None or not isinstance(sides[0], ast.Attribute):
            return False
        return (_dotted(sides[0].value), sides[0].attr, ast.dump(sides[1])) in given

    return bool(asserts) and all(map(read_back, asserts))


def _built(value: ast.expr) -> bool:
    """A class called for one of its own (a fake's answers are the test's)."""
    name = (called(value.func) or "") if isinstance(value, ast.Call) else ""
    return name[:1].isupper() and name not in MOCKS and not name.startswith("Fake")


def _names_itself(func: Func) -> bool:
    """Only says that constants equal their own values, typed again."""

    def retyped(node: ast.stmt) -> bool:
        sides = _sides(node.test, ast.Eq) if isinstance(node, ast.Assert) else None
        name = _dotted(sides[0]).removesuffix(".value") if sides else ""
        constant = name.rpartition(".")[2].isupper() and not name.startswith(".")
        return sides is not None and constant and bool(_constants(sides[1]))

    imports = ast.Import | ast.ImportFrom
    body = [s for s in statements(func) if not isinstance(s, imports)]
    return bool(body) and all(map(retyped, body))


def _mocked_redis(nodes: Iterable[ast.AST]) -> list[int]:
    """Where a Redis is a mock made on the spot. One told to fail is left
    be: the shared fake answers, always."""
    found = []
    for node in nodes:
        fails = getattr(node, "attr", None) or getattr(node, "arg", None)
        if fails == "side_effect":  # ``redis.get.side_effect =``, or a keyword
            return []
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            target = node.targets[0]
            named = isinstance(target, ast.Name) and "redis" in target.id.lower()
            if named and called(node.value.func) in MOCKS:
                found.append(node.lineno)
    return found


# What the source says ----------------------------------------------------


def _dotted(node: ast.expr) -> str:
    """A name as written: ``a.b``; read off anything else, ``.b``."""
    if isinstance(node, ast.Attribute):
        return f"{_dotted(node.value)}.{node.attr}"
    return node.id if isinstance(node, ast.Name) else ""


def _constants(node: ast.expr) -> list[object]:
    """The values ``node`` writes out, one or a list of them; none where
    any is worked out."""
    if isinstance(node, ast.Constant):
        return [node.value]
    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return []
    values = [e.value for e in node.elts if isinstance(e, ast.Constant)]
    return values if len(values) == len(node.elts) else []
