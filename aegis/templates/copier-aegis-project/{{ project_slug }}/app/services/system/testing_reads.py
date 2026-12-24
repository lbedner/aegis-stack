"""The project's tests by the part each covers (``testing_patterns``), as
an agent reads them: a part's own, in its ``ontology`` answer (``of_part``),
and every part's counts (the ``system.tests`` aggregate). Overseer's Tests
page draws the same counts. Read from source when asked, never run."""

import asyncio
from collections.abc import Collection

from pydantic import BaseModel

from app.core.aggregates import Aggregate
from app.core.figures import FIGURES
from app.core.ontology import PartNode
from app.core.ontology.parts import owner_id
from app.core.ontology.summary import UNOWNED
from app.core.ownership import COMPONENT, SERVICE, Owner
from app.core.source_tests import ADVICE
from app.services.system.testing_patterns import Held, Suite, by_owner, weak_in


class TestCounts(BaseModel):
    """How many tests, in how many files, and how many of them are weak:
    they repeat another, or pass whether or not the code works."""

    __test__ = False  # pytest's: a name it would collect
    model_config = FIGURES

    files: int
    tests: int
    weak: int


class Fault(BaseModel):
    """What some weak tests do wrong: why it is, what to do, and the
    ``lines`` they are on, by file."""

    model_config = FIGURES

    fault: str
    why: str
    action: str
    lines: dict[str, list[int]]


class PartTests(TestCounts):
    """A part's tests, its weak ones by what is wrong with them."""

    faults: tuple[Fault, ...]


class TestFigures(BaseModel):
    """Each part's tests, by its node id (``service:ai``), one not here
    having none; ``unowned``: those of shared code, or of several parts at
    once."""

    __test__ = False
    model_config = FIGURES

    parts: dict[str, TestCounts]


def counts(held: Collection[Suite]) -> TestCounts:
    cases = [case for suite in held for case in suite.cases]
    return TestCounts(
        files=len(held), tests=len(cases), weak=sum(bool(c.weak) for c in cases)
    )


def told_of(node: str) -> bool:
    """Whether ``node`` (an id) is of a kind that has tests of its own."""
    return node.partition(":")[0] in (SERVICE, COMPONENT)


def of_part(node: PartNode, every: Held | None = None) -> PartTests | None:
    """``node``'s tests. None for shared code and a sub-part (its service's
    are told whole), and in a build that leaves the tests out. ``every``
    (``by_owner``) is given where several parts are asked of together."""
    if node.owner or not told_of(node.id):
        return None
    every = by_owner() if every is None else every
    if not every:
        return None
    held = every.get(Owner(node.kind.value, node.name), [])
    faults = []
    for weak, found in weak_in(held).items():
        advice = ADVICE[weak]
        lines: dict[str, list[int]] = {}
        for suite, _, line in found:
            lines.setdefault(suite.file, []).append(line)
        faults.append(
            Fault(fault=advice.fault, why=advice.why, action=advice.action, lines=lines)
        )
    return PartTests(**dict(counts(held)), faults=tuple(faults))


async def figures(session: None, days: int | None) -> TestFigures:
    every = await asyncio.to_thread(by_owner)
    return TestFigures(
        parts={
            owner_id(owner, None) or UNOWNED: counts(held)
            for owner, held in every.items()
        }
    )


TESTS = Aggregate(
    "tests",
    "Each part's tests and how many are weak (they repeat another, or pass"
    " whether or not the code works), by its id, a part not listed having none:"
    " which part's tests to look at first."
    ' Which ones, and what to do: ontology(node="<id>") under `tests`',
    figures,
    database=False,
    dated=False,
)
