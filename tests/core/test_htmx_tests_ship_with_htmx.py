"""A test for the htmx Overseer page ships only to a project that has htmx.

The worker and scheduler listed their Overseer page tests as primary files,
so ``aegis add scheduler`` on a project without htmx copied in
``tests/web/test_overseer_scheduler.py``, which imports
``app.components.web_frontend`` and broke the project's test collection.
Services already gate theirs on ``include_htmx``; every spec does now, and
the scheduler's add path honours the same gates as everyone else's. Asked
with every other option on: the voice pages' tests were listed under voice
alone, so ``aegis add ai[sqlite,voice]`` copied them in.
"""

from __future__ import annotations

import pytest

from aegis.constants import AnswerKeys
from aegis.core.component_files import get_component_files
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES
from tests.core.conftest import maximal_answers

ALL = {**COMPONENTS, **SERVICES}
SPECS = sorted(name for name in ALL if name != "htmx")
# A project with everything but htmx.
WITHOUT_HTMX = (
    maximal_answers("htmx")
    | {group: True for spec in ALL.values() for group in spec.files.extras}
    | {AnswerKeys.HTMX: False}
)


WEB = ("app/components/web_frontend", "tests/web", "tests/js")


@pytest.mark.parametrize("name", SPECS)
def test_no_file_of_the_web_frontend_ships_without_it(name: str) -> None:
    added = get_component_files(name, answers=WITHOUT_HTMX)
    assert not [p for p in added if p.startswith(WEB)]


def test_the_web_frontend_owns_its_folders() -> None:
    """A file no spec lists ships to every project."""
    assert set(WEB) <= set(COMPONENTS["htmx"].files.primary)


@pytest.mark.parametrize("name", ["scheduler", "worker"])
def test_the_page_test_still_ships_with_the_overseer(name: str) -> None:
    """The Overseer pages are auth's (its ``include_htmx`` group), so a page
    test needs htmx and auth beside the component it tests."""
    added = get_component_files(
        name, answers={"include_htmx": True, "include_auth": True}
    )
    assert f"tests/web/test_overseer_{name}.py" in added


@pytest.mark.parametrize("name", ["scheduler", "worker"])
def test_removing_the_spec_still_takes_its_page_test(name: str) -> None:
    assert f"tests/web/test_overseer_{name}.py" in get_component_files(name, full=True)
