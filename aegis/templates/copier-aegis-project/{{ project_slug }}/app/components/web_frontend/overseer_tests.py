"""Overseer > Tests: the project's own tests by the part of the app each
covers, and in each part the ones that repeat another or pass whether or
not the code works (``testing_patterns``): what is wrong, what to do, and
each at its line. Advice: nothing is held on it. Then the classes handed
their tests by a base, and which. The tests are read from their source,
never run."""

import asyncio
from typing import Any

from app.core.ownership import Owner
from app.core.parts import Category
from app.core.source_tests import ADVICE
from app.services.system.models import ComponentStatus
from app.services.system.testing_patterns import Suite, by_owner, weak_in
from app.services.system.testing_reads import counts
from app.services.system.ui import get_component_title, registry_key

from .overseer_nav import NavItem, SectionRequest
from .rendering import status_cell

SECTIONS = ((None, {"overview": "Tests"}),)
ITEM = NavItem(
    group="tests",
    name="tests",
    title="Tests",
    url="/overseer/tests",
    status="",
    component=ComponentStatus(name="tests", message=""),
    concern=Category.PLATFORM,
)
COLUMNS = [
    {"key": "part", "label": "Part", "kind": "link"},
    {"key": "files", "label": "Files", "kind": "int", "align": "right"},
    {"key": "tests", "label": "Tests", "kind": "int", "align": "right"},
    {"key": "state", "label": "Weak", "kind": "status", "align": "right"},
]


def _part(owner: Owner | None) -> dict[str, str]:
    if owner is None:
        return {"label": "No one part", "sub": "Shared code, or several parts at once"}
    return {"label": get_component_title(registry_key(f"{owner.kind}s", owner.name))}


def _todos(held: list[Suite]) -> list[dict[str, Any]]:
    """The weak tests of ``held`` as the shared list (``todos``) draws
    them: by what is wrong, each at its line, by its name."""
    return [
        {
            "action": f"{ADVICE[weak].fault} ({len(found)})",
            "about": f"{ADVICE[weak].why} {ADVICE[weak].action}.",
            "tone": "warn",
            "places": [
                {"path": suite.file, "line": line, "note": case.name}
                for suite, case, line in found
            ],
        }
        for weak, found in weak_in(held).items()
    ]


def _handed(held: list[Suite]) -> list[dict[str, Any]]:
    """The classes of ``held`` whose tests a base hands them (``Creates``),
    in the same list: by base, its tests once, each class at its line."""
    # By base: its tests, and its classes' places, each once and in order.
    found: dict[str, tuple[dict[str, None], dict[tuple[str, int], dict[str, Any]]]] = {}
    for suite in held:
        for case in suite.cases:
            if case.base:
                name, _, test = case.name.rpartition(".")
                tests, places = found.setdefault(case.base, ({}, {}))
                tests[test] = None
                places[suite.file, case.line] = {
                    "path": suite.file,
                    "line": case.line,
                    "note": name,
                }
    return [
        {
            "action": f"{base} ({len(places)})",
            "about": " ".join(
                f"{test.removeprefix('test_').replace('_', ' ').capitalize()}."
                for test in tests
            ),
            "tone": "ok",
            "places": list(places.values()),
        }
        for base, (tests, places) in found.items()
    ]


def _row(owner: Owner | None, held: list[Suite]) -> dict[str, Any]:
    found = counts(held)
    weak = found.weak
    todo = _todos(held) + _handed(held)
    return {
        **dict(found),
        "part": _part(owner),
        "state": status_cell(f"{weak:,}" if weak else "None", "warn" if weak else "ok"),
        "todo": todo,
        "flat": not todo,
    }


def _view() -> dict[str, Any]:
    """Each part's tests, the part with most weak ones first; those that
    are no one part's last."""
    held = by_owner()
    shared = held.pop(None, None)
    rows = [_row(owner, found) for owner, found in held.items()]
    rows.sort(key=lambda row: (-row["weak"], row["part"]["label"]))
    if shared:
        rows.append(_row(None, shared))
    tests, weak = (sum(row[key] for row in rows) for key in ("tests", "weak"))
    return {
        "section_subtitle": "Every test, by the part of the app it covers.",
        "test_columns": COLUMNS,
        "test_parts": rows,
        "test_figures": [
            {"label": "Tests", "value": f"{tests:,}"},
            {"label": "Files", "value": f"{sum(row['files'] for row in rows):,}"},
            {
                "label": "Weak tests",
                "value": f"{weak:,}",
                "tone": "warn" if weak else "ok",
                "caption": "Repeat another, or pass whether or not the code works",
            },
        ],
    }


async def section_context(
    section: str, component: ComponentStatus, req: SectionRequest
) -> dict[str, Any]:
    return await asyncio.to_thread(_view)
