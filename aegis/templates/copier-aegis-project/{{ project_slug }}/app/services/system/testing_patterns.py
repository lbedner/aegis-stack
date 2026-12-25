"""The test pattern: the project's own tests, read from their source
(``app.core.source_tests``) and never run. An instance is a file of tests;
its findings are the tests in it that repeat another, or that pass whether
or not the code works. Every rule is advice: it is shown and said on a
change, and holds none."""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core import source_index
from app.core.log import logger
from app.core.ownership import Owner, tested
from app.core.source_constants import Constants, UnreadError
from app.core.source_members import Source
from app.core.source_tests import (
    ADVICE,
    TEST_FILES,
    Advice,
    Case,
    Weak,
    cases,
    is_test,
)
from app.services.system.patterns import (
    PROJECT_ROOT,
    Pattern,
    Rule,
    SourceText,
    Step,
)

TESTS = "tests"
# The tests of a POST that creates something (``Creates``); with a database.
CREATES = f"{TESTS}/_creates.py"
# A test to copy sets something up, acts on it and checks it.
WHOLE = 3


@dataclass(frozen=True)
class Suite:
    """A file of tests."""

    root: Path
    path: str  # under ``tests/``
    cases: tuple[Case, ...]

    @property
    def owner(self) -> Owner | None:
        """The part it tests (``ownership``); None for no one part's."""
        return tested(self.root, self.file, source_index.project())

    @property
    def file(self) -> str:
        return f"{TESTS}/{self.path}"

    @property
    def example(self) -> Case:
        """Its test most worth copying."""
        return max(self.cases, key=_worth)

    def places(self, *kinds: Weak) -> list[str]:
        """The ``path:line`` of each test weak in one of ``kinds``."""
        lines = [at for case in self.cases for kind, at in case.weak if kind in kinds]
        return [f"{self.file}:{line}" for line in sorted(lines)]


def _worth(case: Case) -> tuple[bool, bool, bool, int]:
    """Whole, says why, holds a table of values, and short."""
    whole = case.statements >= WHOLE
    return whole, case.documented, case.parametrized, case.start - case.end


def suites(source: Any = None) -> list[tuple[str, Suite]]:
    """Every file of tests. ``source`` may be another root (tests);
    anything else means this project."""
    root = source if isinstance(source, Path) else PROJECT_ROOT
    return [(suite.path, suite) for suite in _read(root)]


# Files of tests by the part each covers; None: no one part's.
Held = dict[Owner | None, list[Suite]]


def by_owner() -> Held:
    """This project's files of tests by the part each covers."""
    held: Held = {}
    for _, suite in suites():
        held.setdefault(suite.owner, []).append(suite)
    return held


def weak_in(held: Iterable[Suite]) -> dict[Weak, list[tuple[Suite, Case, int]]]:
    """The weak tests of ``held`` by what is wrong with them, each at its
    line, in the order the advice is told."""
    found: dict[Weak, list[tuple[Suite, Case, int]]] = {weak: [] for weak in ADVICE}
    for suite in held:
        for case in suite.cases:
            for weak, line in case.weak:
                found[weak].append((suite, case, line))
    return {weak: places for weak, places in found.items() if places}


def _read(root: Path) -> Iterator[Suite]:
    """Read from disk rather than the source index, which keeps all it
    reads: the tests are more source than the app. Only a file with a class
    to follow, and its base's, go through one."""
    paths = sorted(p for p in source_index.walk(root, TESTS) if p.endswith(".py"))
    source = Source(source_index.Index(root, paths))
    for path in paths:
        if Path(path).match(TEST_FILES):
            suite = _suite(root, path, source_index.changed_at(root, path))
            if found := tuple(_followed(suite, source)):
                yield replace(suite, cases=found)


def _followed(suite: Suite, source: Source) -> Iterator[Case]:
    """``suite``'s tests, a class handed some by its bases having each
    under its own name, at its own line. A library's base says nothing."""
    module = source_index.module_name(suite.file)
    for case in suite.cases:
        if not case.base:
            yield case
            continue
        for name, (home, member) in source.methods((module, case.name)).items():
            base = (member or "").rpartition(".")[0]
            if is_test(name) and (home, base) != (module, case.name):
                yield replace(case, name=f"{case.name}.{name}", base=base)


def created_at() -> list[str] | None:
    """The paths this project's ``Creates`` classes are for; None where it
    has no ``Creates``."""
    return _created_at(PROJECT_ROOT)


@lru_cache(maxsize=1)
def _created_at(root: Path) -> list[str] | None:
    """Read once a process: every route is held to it."""
    if not (root / CREATES).is_file():
        return None
    constants, found = Constants(source_index.at(root)), []
    for _, suite in suites(root):
        module = source_index.module_name(suite.file)
        handed = (c.name.rpartition(".")[0] for c in suite.cases if c.base == "Creates")
        for cls in dict.fromkeys(handed):
            try:
                found.append(str(constants.given((module, cls), "path")))
            except UnreadError:
                logger.warning("A Creates class's path is not literal", test=cls)
    return found


@lru_cache(maxsize=4096)
def _suite(root: Path, path: str, changed: float | None) -> Suite:
    """``path``'s tests, read once a change (``changed``): the app's reload
    does not watch them. None in a file that cannot be read."""
    found: tuple[Case, ...] = ()
    try:
        found = tuple(cases((root / path).read_text(encoding="utf-8")))
    except (OSError, SyntaxError, ValueError):
        logger.warning("A pattern skipped an unreadable module", path=path)
    return Suite(root, path.removeprefix(f"{TESTS}/"), found)


def _example(suite: Suite) -> SourceText:
    lines = (suite.root / suite.file).read_text(encoding="utf-8").splitlines()
    return SourceText.of(suite.example, tuple(lines), suite.file)


def _rule(kind: Weak, advice: Advice) -> Rule:
    return Rule(
        kind.value,
        advice.title,
        advice.why,
        lambda suite: not suite.places(kind),
        evidence=lambda suite: suite.places(kind),
        action=advice.action,
    )


def _step(label: str, detail: str, *kinds: Weak) -> Step:
    return Step(label, detail, follows=lambda suite: not suite.places(*kinds))


TEST = Pattern(
    key="test",
    title="Test",
    summary=(
        "A test sets something up, acts once and checks the one thing that "
        "should have happened, so it fails when the code breaks and only then."
    ),
    steps=(
        _step(
            "Set up",
            "With the shared fixtures and fakes in tests/",
            Weak.MOCKS_REDIS,
        ),
        _step(
            "Act",
            "Once per behavior; more values are rows of one table",
            Weak.REPEATS,
            Weak.ONE_TABLE,
        ),
        _step(
            "Check",
            "The one outcome that should be, worked out by the code",
            Weak.ECHO,
            Weak.EITHER_WAY,
            Weak.ANY_WORD,
            Weak.NAMES_ITSELF,
        ),
    ),
    rules=tuple(_rule(kind, advice) for kind, advice in ADVICE.items()),
    discover=suites,
    function=_example,
    rank=lambda suite: _worth(suite.example),
    subject=lambda suite: source_index.module_name(suite.file),
)
