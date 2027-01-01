"""A file that changes with the stack is written by something when it changes.

The render-diff engine writes what is shared, a part's ``FileManifest`` what
is its own, and ``_ENGINE_UNSAFE_PATHS`` names the two files something else
writes. One that falls through all three ships stale in every existing
project, and nothing says so (#814).
"""

import pytest

from aegis.core.component_files import (
    _ENGINE_UNSAFE_PATHS,
    get_all_owned_paths,
    get_shared_scope,
)
from aegis.core.render_diff import RenderDiffEngine
from tests.core.conftest import maximal_answers, minimal_answers

Survey = tuple[set[str], set[str]]


@pytest.fixture(scope="module")
def survey(template_engine: RenderDiffEngine) -> Survey:
    """The paths a minimal stack and a full one render differently, and those
    that no plain render can make at all."""
    minimal, maximal = minimal_answers(), maximal_answers()
    differ, unrenderable = set(), set()
    for path in template_engine.discover_paths():
        try:
            small, full = (template_engine._render(path, a) for a in (minimal, maximal))
        except Exception:  # noqa: BLE001 - which ones may is asserted below
            unrenderable.add(path)
            continue
        if small != full:
            differ.add(path)
    return differ, unrenderable


def test_every_file_that_changes_with_the_stack_is_written_by_something(
    template_engine: RenderDiffEngine, survey: Survey
) -> None:
    differ, _ = survey
    shared = set(get_shared_scope(template_engine.discover_paths()))
    assert differ - shared - get_all_owned_paths() == differ & _ENGINE_UNSAFE_PATHS


def test_what_only_copier_can_render_is_left_to_it(survey: Survey) -> None:
    """The engine raises on it, and with it the whole add."""
    _, unrenderable = survey
    assert unrenderable <= _ENGINE_UNSAFE_PATHS


def test_only_these_are_kept_from_the_engine(template_engine: RenderDiffEngine) -> None:
    """A path added to the list is dropped, and every other test here takes
    being on it for an answer."""
    assert {
        ".copier-answers.yml",  # Copier's own, rendered with its ``_copier_conf``
        "alembic/env.py",  # written with the first migration
    } == _ENGINE_UNSAFE_PATHS
    assert set(template_engine.discover_paths()) >= _ENGINE_UNSAFE_PATHS
    assert not _ENGINE_UNSAFE_PATHS & get_all_owned_paths()


def test_migration_tools_join_shared_scope_only_with_alembic(
    template_engine: RenderDiffEngine,
) -> None:
    """Without ``alembic/``, an ``aegis add`` that needs no migration leaves
    ``app/cli/migrate_*.py`` out of shared scope; with ``alembic/``, the
    render-diff engine still updates them (#1448)."""
    from aegis.core.migration_generator import MIGRATION_TOOL_FILES

    paths = template_engine.discover_paths()
    tools = set(MIGRATION_TOOL_FILES)
    assert tools <= set(get_shared_scope(paths))
    assert not (tools & set(get_shared_scope(paths, has_alembic=False)))
