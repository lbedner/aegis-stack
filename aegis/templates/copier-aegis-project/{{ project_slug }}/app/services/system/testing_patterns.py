"""The test pattern: the project's own tests, read from their source
(``app.core.source_tests``) and never run. An instance is a file of tests;
its findings are the tests in it that repeat another, or that pass whether
or not the code works. Every rule is advice: it is shown and said on a
change, and holds none."""

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core import source_index
from app.core.log import logger
from app.core.source_tests import ADVICE, TEST_FILES, Advice, Case, Weak, cases
from app.services.system.patterns import (
    PROJECT_ROOT,
    Pattern,
    Rule,
    SourceText,
    Step,
)

TESTS = "tests"
# A test to copy sets something up, acts on it and checks it.
WHOLE = 3


@dataclass(frozen=True)
class Suite:
    """A file of tests."""

    root: Path
    path: str  # under ``tests/``
    cases: tuple[Case, ...]

    @property
    def group(self) -> str:
        """The part of the tests it is in: ``services/ai``."""
        return "/".join(self.path.split("/")[:-1][:2]) or TESTS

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


def _files(root: Path) -> list[str]:
    found = source_index.walk(root, TESTS)
    return sorted(path for path in found if Path(path).match(TEST_FILES))


def edited() -> tuple[int, float]:
    """How many files of tests there are, and when one last changed: the
    app's reload, which clears what is read once, does not watch them."""
    times = [(PROJECT_ROOT / path).stat().st_mtime for path in _files(PROJECT_ROOT)]
    return len(times), max(times, default=0.0)


def _read(root: Path) -> Iterator[Suite]:
    """Read from disk rather than the source index, which keeps what it
    reads: the tests are more source than the app, and asked for rarely."""
    for path in _files(root):
        try:
            found = tuple(cases((root / path).read_text(encoding="utf-8")))
        except (OSError, SyntaxError, ValueError):
            logger.warning("A pattern skipped an unreadable module", path=path)
            continue
        if found:
            yield Suite(root, path.removeprefix(f"{TESTS}/"), found)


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
