"""Overseer > Tests: the project's own tests by the part of the app each
covers, and in each part the ones that repeat another or pass whether or
not the code works (``testing_patterns``): what is wrong, what to do, and
each at its line. Advice: nothing is held on it. The tests are read from
their source, never run."""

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


def _row(owner: Owner | None, held: list[Suite]) -> dict[str, Any]:
    found = counts(held)
    weak = found.weak
    return {
        **dict(found),
        "part": _part(owner),
        "state": status_cell(f"{weak:,}" if weak else "None", "warn" if weak else "ok"),
        "todo": _todos(held),
        "flat": not weak,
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
