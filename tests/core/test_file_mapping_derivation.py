"""A spec's files are what add copies and remove deletes, so each it lists
has to be in the template: a stale path is one no ``aegis init`` would match.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from aegis.constants import AnswerKeys, StorageBackends
from aegis.core import manual_updater
from aegis.core.component_files import (
    get_component_cleanup_paths,
    get_component_files,
)
from aegis.core.components import (
    COMPONENTS,
    LEGACY_GENERATED_ONLY_FILES,
    ComponentType,
)
from aegis.core.manual_updater import ManualUpdater
from aegis.core.post_gen_tasks import get_component_file_mapping
from aegis.core.services import SERVICES
from tests.core._templates import PROJECT

ALL_SPECS = {**COMPONENTS, **SERVICES}
NON_CORE_SPECS = {
    name: spec
    for name, spec in ALL_SPECS.items()
    if not (name in COMPONENTS and spec.type == ComponentType.CORE)
}


# Pattern D (post_gen_tasks.cleanup_components) renames the chosen worker
# backend's ``<name>_<backend>.py`` to a canonical ``<name>.py`` at
# generation, so the canonical name only exists in a generated project, not
# the template tree. A manifest path that points at such a canonical resolves
# if any backend variant of it ships.
_BACKEND_RENAME_SUFFIXES = ("_dramatiq.py", "_taskiq.py")


def _scheduler(backend: str) -> dict[str, object]:
    return {AnswerKeys.SCHEDULER_BACKEND: backend}


def _resolves_in_template(rel_path: str) -> bool:
    """True if a manifest path maps to a real template file/dir/variant.

    A path may ship as a plain file, a ``.jinja`` template, a directory, or
    (for backend-renamed files) only as its backend variants.
    """
    if rel_path in LEGACY_GENERATED_ONLY_FILES:
        return True
    base = PROJECT / rel_path
    if base.exists() or Path(f"{base}.jinja").exists():
        return True
    if rel_path.endswith(".py"):
        stem = rel_path[: -len(".py")]
        for suffix in _BACKEND_RENAME_SUFFIXES:
            variant = PROJECT / f"{stem}{suffix}"
            if variant.exists() or Path(f"{variant}.jinja").exists():
                return True
    return False


def test_core_components_are_never_cleaned_up() -> None:
    """backend and frontend ship in every project."""
    assert not {"backend", "frontend"} & get_component_file_mapping().keys()


@pytest.mark.parametrize("name", sorted(NON_CORE_SPECS))
def test_every_path_a_spec_lists_is_in_the_template(name: str) -> None:
    """Its marker too: ``aegis update`` reads which parts a project has off
    theirs, so a stale one risks the update deleting the part's files."""
    spec = NON_CORE_SPECS[name]
    assert spec.files.primary and spec.marker_path
    extras = [path for paths in spec.files.extras.values() for path in paths]
    listed = [spec.marker_path, *spec.files.primary, *extras]
    assert [path for path in listed if not _resolves_in_template(path)] == []
    assert not [p for p in listed if p.startswith("/") or ".." in Path(p).parts]


@pytest.mark.parametrize("backend", [StorageBackends.SQLITE, StorageBackends.POSTGRES])
def test_scheduler_remove_matches_db_backend_footprint(backend: str) -> None:
    """Removal takes everything a database backend adds, plus the web
    Overseer page test, which only an htmx project gets."""
    files = set(get_component_files("scheduler", answers=_scheduler(backend)))
    full = set(get_component_files("scheduler", full=True))
    htmx_only = set(COMPONENTS["scheduler"].files.extras["include_htmx"])
    assert files == full - htmx_only
    assert htmx_only <= full


def test_add_worker_skips_legacy_load_test_without_warning(
    make_project: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Adding worker on a fresh project must not warn about legacy load_test.py."""
    warnings: list[str] = []
    monkeypatch.setattr(manual_updater.brand, "warn", warnings.append)
    project = make_project()

    result = ManualUpdater(project).add_component("worker", run_post_gen=False)

    assert result.success
    assert not [w for w in warnings if "Template not found" in w]


def test_add_component_still_warns_for_non_legacy_missing_template(
    make_project: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing template path not marked legacy-only must still warn."""
    warnings: list[str] = []
    missing = "app/services/definitely_missing.py"
    monkeypatch.setattr(manual_updater.brand, "warn", warnings.append)
    monkeypatch.setattr(
        manual_updater,
        "get_component_files",
        lambda component, answers=None: [missing],
    )
    project = make_project()

    ManualUpdater(project).add_component("worker", run_post_gen=False)

    assert any(f"Template not found for: {missing}" in w for w in warnings)


def test_remove_worker_still_deletes_legacy_load_test_py(
    make_project: Callable[..., Path],
) -> None:
    """Removing worker must still delete legacy app/services/load_test.py."""
    legacy_path = "app/services/load_test.py"
    assert legacy_path in get_component_cleanup_paths("worker")
    project = make_project(
        files={legacy_path: "# legacy flat module\n"},
        include_worker=True,
    )

    result = ManualUpdater(project).remove_component("worker")

    assert result.success
    assert not (project / legacy_path).exists()
