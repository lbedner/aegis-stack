"""An add that leaves conflicts stops for them, and ``--finish`` completes it.

Writing a migration imports the app, and a file with conflict markers in it
does not import: the markers stay for the user, and what the add still had to
write waits.
"""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core import migration_generator
from aegis.core.copier_manager import load_copier_answers
from aegis.core.copier_updater import pending_path
from aegis.core.manual_updater import PENDING_ADD, ManualUpdater, UpdateResult
from tests._git import git, repo
from tests.cli._project import done_on, run_on
from tests.cli.conftest import ProjectFactory
from tests.cli.test_utils import CLITestResult, run_aegis_command

SHARED = Path("app/core/config.py")  # imported by migration generation
MARKERS = "<<<<<<< your project\nmine = 1\n=======\ntheirs = 1\n>>>>>>> new template\n"


def _conflict_in(monkeypatch: pytest.MonkeyPatch, method: str) -> None:
    """``method`` of the updater leaves markers in a shared module, as a real
    merge does."""
    real = getattr(ManualUpdater, method)

    def merged_with_markers(self: ManualUpdater, *args: Any, **kwargs: Any) -> Any:
        found = real(self, *args, **kwargs)
        shared = self.project_path / SHARED
        if MARKERS not in shared.read_text():
            shared.write_text(shared.read_text() + MARKERS)
        return found

    monkeypatch.setattr(ManualUpdater, method, merged_with_markers)


def _resolve(project: Path) -> None:
    shared = project / SHARED
    assert MARKERS in shared.read_text()
    shared.write_text(shared.read_text().replace(MARKERS, ""))


def _finish(project: Path) -> CLITestResult:
    return run_aegis_command("add-service", "--finish", "--project-path", str(project))


def _revisions(project: Path, name: str) -> int:
    return len(list((project / "alembic/versions").glob(f"*_{name}.py")))


def _has_backup(project: Path) -> bool:
    return "aegis-backup" in git(project, "tag", "--list")


@pytest.mark.slow
def test_an_add_stops_for_a_conflict_and_finishes_once_it_is_resolved(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = project_factory("base_with_database")
    with monkeypatch.context() as during:
        _conflict_in(during, "add_component")
        done_on(project, "add-service", "auth")

    # Stopped: its files are in, nothing imported the markers.
    assert load_copier_answers(project)["include_auth"] is True
    assert MARKERS in (project / SHARED).read_text()
    assert (_revisions(project, "auth"), _has_backup(project)) == (0, True)

    # Not before they are gone.
    refused = _finish(project)
    assert refused.returncode == 1
    assert str(SHARED) in refused.stdout + refused.stderr
    assert _revisions(project, "auth") == 0

    # A migration that fails leaves it to be finished.
    _resolve(project)
    with monkeypatch.context() as during:
        during.setattr(ManualUpdater, "write_schema", lambda *_, **__: False)
        assert _finish(project).returncode == 1
    assert _has_backup(project)

    finished = _finish(project)
    assert finished.returncode == 0, finished.stderr
    assert (_revisions(project, "auth"), _has_backup(project)) == (1, False)

    # Once.
    assert _finish(project).returncode == 1
    assert _revisions(project, "auth") == 1


@pytest.mark.slow
def test_what_a_plugin_requires_stops_and_finishes_the_same_way(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis add <plugin>`` installs its services through ``add_service``."""
    project = project_factory("base_with_database")
    with monkeypatch.context() as during:
        _conflict_in(during, "add_component")
        stopped = ManualUpdater(project).add_service("auth", run_post_gen=False)
    assert stopped.success
    assert str(SHARED) in (stopped.held or "")

    _resolve(project)
    finished = _finish(project)
    assert finished.returncode == 0, finished.stderr
    assert _revisions(project, "auth") == 1


@pytest.mark.slow
def test_a_component_with_tables_stops_whether_it_comes_or_goes(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis add`` and ``aegis remove`` stop where ``add-service`` does
    (#2202), and ``--finish`` writes the revision each held."""
    project = project_factory("base_with_database")
    for command, revision in (("add", "secrets"), ("remove", "remove_secrets")):
        with monkeypatch.context() as during:
            _conflict_in(during, "_regenerate_shared_files")
            stopped = run_on(project, command, "secrets")
        said = stopped.stdout + stopped.stderr
        assert (stopped.returncode, "--finish" in said) == (0, True), said
        assert _revisions(project, revision) == 0

        _resolve(project)
        finished = _finish(project)
        assert finished.returncode == 0, finished.stdout + finished.stderr
        assert _revisions(project, revision) == 1


# What is held -------------------------------------------------------------


@pytest.fixture
def marked(tmp_path: Path) -> ManualUpdater:
    """An updater on a repo whose shared file holds a conflict."""
    updater = ManualUpdater.__new__(ManualUpdater)
    updater.project_path = repo(tmp_path, {str(SHARED): MARKERS})
    return updater


def _held(updater: ManualUpdater) -> dict[str, Any]:
    """What ``--finish`` reads."""
    return json.loads(pending_path(updater.project_path, PENDING_ADD).read_text())


def test_a_plugins_tables_are_held_too(
    marked: ManualUpdater, monkeypatch: pytest.MonkeyPatch
) -> None:
    def written(*_: Any, **__: Any) -> None:
        pytest.fail("a migration was written past a marker")

    monkeypatch.setattr(migration_generator, "generate_plugin_migrations", written)
    ledger = SimpleNamespace(name="ledger", migrations=("ledger",))

    assert marked.write_schema_or_hold([], plugins=[ledger])

    assert _held(marked)["plugins"] == ["ledger"]


def test_a_second_hold_keeps_the_first(marked: ManualUpdater) -> None:
    """An add held, then a remove held: one ``--finish`` finishes both."""
    marked.write_schema_or_hold(["blog"], backup_tag="tag-1")
    marked.write_schema_or_hold([], drops=["secrets"])

    held = _held(marked)
    assert (held["services"], held["drops"]) == (["blog"], ["secrets"])
    assert held["backup_tag"] == "tag-1"


def test_a_held_add_is_done_not_failed(
    marked: ManualUpdater, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its files are in: what is left is said, not that it failed."""
    monkeypatch.setattr(
        ManualUpdater,
        "add_component",
        lambda *_, **__: UpdateResult(component="blog", success=True),
    )
    result = marked.add_service("blog", run_post_gen=False)
    assert result.success
    assert "--finish" in (result.held or "")
