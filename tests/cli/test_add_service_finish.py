"""An add that leaves conflicts stops for them, and ``--finish`` completes it.

Adding ``auth[guest]`` to a customised project (2026-11-25) merged four
shared files with conflict markers, then generated migrations: that
imports the app, the import hit a marker, and the whole add rolled back.
An add with any conflict could never complete. Now it stops where
``update`` does: the markers stay for the user, nothing imports them, and
``aegis add-service --finish`` writes and applies the schema once they
are resolved.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from aegis.core.manual_updater import ManualUpdater, UpdateResult
from tests.cli.conftest import ProjectFactory
from tests.cli.test_utils import run_aegis_command

SHARED = Path("app/core/config.py")  # imported by migration generation
MARKERS = "<<<<<<< your project\nmine = 1\n=======\ntheirs = 1\n>>>>>>> new template\n"


def _git(project: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=project, capture_output=True, text=True, check=True
    ).stdout


def _auth_enabled(project: Path) -> bool:
    answers = yaml.safe_load((project / ".copier-answers.yml").read_text())
    return answers.get("include_auth") is True


def _auth_revisions(project: Path) -> list[Path]:
    return list((project / "alembic" / "versions").glob("*_auth.py"))


def _leave_a_conflict(monkeypatch: pytest.MonkeyPatch) -> None:
    """The merge leaves markers in a shared module, as a real one does."""
    real = ManualUpdater.add_component

    def merged_with_markers(
        self: ManualUpdater, *args: Any, **kwargs: Any
    ) -> UpdateResult:
        result = real(self, *args, **kwargs)
        shared = self.project_path / SHARED
        if MARKERS not in shared.read_text():
            shared.write_text(shared.read_text() + MARKERS)
        return result

    monkeypatch.setattr(ManualUpdater, "add_component", merged_with_markers)


def _resolve(project: Path) -> None:
    shared = project / SHARED
    shared.write_text(shared.read_text().replace(MARKERS, ""))


@pytest.fixture
def conflicted(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    project = project_factory("base_with_database")
    _leave_a_conflict(monkeypatch)
    result = run_aegis_command(
        "add-service", "auth", "--project-path", str(project), "--yes"
    )
    assert result.returncode == 0, result.stderr
    monkeypatch.undo()
    return project


@pytest.mark.slow
class TestAConflictedAdd:
    def test_keeps_what_it_wrote_and_the_markers(self, conflicted: Path) -> None:
        assert _auth_enabled(conflicted)
        assert MARKERS in (conflicted / SHARED).read_text()

    def test_writes_no_schema_while_the_markers_stand(self, conflicted: Path) -> None:
        assert _auth_revisions(conflicted) == []

    def test_keeps_its_backup_point(self, conflicted: Path) -> None:
        assert "aegis-backup" in _git(conflicted, "tag", "--list")


@pytest.mark.slow
class TestFinish:
    def test_is_refused_while_a_conflict_remains(self, conflicted: Path) -> None:
        result = run_aegis_command(
            "add-service", "--finish", "--project-path", str(conflicted)
        )
        assert result.returncode == 1
        assert str(SHARED) in result.stdout + result.stderr
        assert _auth_revisions(conflicted) == []

    def test_writes_the_schema_once_resolved(self, conflicted: Path) -> None:
        _resolve(conflicted)
        result = run_aegis_command(
            "add-service", "--finish", "--project-path", str(conflicted)
        )
        assert result.returncode == 0, result.stderr
        assert len(_auth_revisions(conflicted)) == 1
        assert "aegis-backup" not in _git(conflicted, "tag", "--list")

    def test_has_nothing_to_finish_twice(self, conflicted: Path) -> None:
        _resolve(conflicted)
        run_aegis_command("add-service", "--finish", "--project-path", str(conflicted))
        again = run_aegis_command(
            "add-service", "--finish", "--project-path", str(conflicted)
        )
        assert again.returncode == 1

    def test_a_failed_migration_keeps_it_finishable(
        self, conflicted: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _resolve(conflicted)
        monkeypatch.setattr(ManualUpdater, "write_schema", lambda *_, **__: False)
        failed = run_aegis_command(
            "add-service", "--finish", "--project-path", str(conflicted)
        )
        assert failed.returncode == 1
        assert "aegis-backup" in _git(conflicted, "tag", "--list")

        monkeypatch.undo()
        again = run_aegis_command(
            "add-service", "--finish", "--project-path", str(conflicted)
        )
        assert again.returncode == 0, again.stderr
        assert len(_auth_revisions(conflicted)) == 1


@pytest.mark.slow
def test_a_plugin_dependency_that_stops_on_conflicts_is_finishable(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis add <plugin>`` installs its services through
    ``ManualUpdater.add_service``; its stop points at ``--finish`` too."""
    project = project_factory("base_with_database")
    _leave_a_conflict(monkeypatch)
    stopped = ManualUpdater(project).add_service("auth", run_post_gen=False)
    monkeypatch.undo()
    assert stopped.success
    assert str(SHARED) in (stopped.held or "")

    _resolve(project)
    finished = run_aegis_command(
        "add-service", "--finish", "--project-path", str(project)
    )
    assert finished.returncode == 0, finished.stderr
    assert len(_auth_revisions(project)) == 1


def _conflict_on_regen(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every shared-file regeneration (add's and remove's) leaves markers."""
    real = ManualUpdater._regenerate_shared_files

    def merged_with_markers(self: ManualUpdater, *args: Any, **kwargs: Any) -> Any:
        found = real(self, *args, **kwargs)
        shared = self.project_path / SHARED
        if MARKERS not in shared.read_text():
            shared.write_text(shared.read_text() + MARKERS)
        return found

    monkeypatch.setattr(ManualUpdater, "_regenerate_shared_files", merged_with_markers)


def _revisions(project: Path, name: str) -> list[Path]:
    return list((project / "alembic" / "versions").glob(f"*{name}*.py"))


def _finish(project: Path) -> None:
    _resolve(project)
    done = run_aegis_command("add-service", "--finish", "--project-path", str(project))
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.slow
def test_a_component_with_tables_stops_on_conflicts_and_finishes(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis add`` and ``aegis remove`` stop where ``add-service`` does
    (#2202): no revision written past a marker, and ``--finish`` writes
    the one each held."""
    project = project_factory("base_with_database")

    _conflict_on_regen(monkeypatch)
    added = run_aegis_command("add", "secrets", "--project-path", str(project), "--yes")
    assert added.returncode == 0, added.stdout + added.stderr
    assert "--finish" in added.stdout
    assert _revisions(project, "secrets") == []
    monkeypatch.undo()
    _finish(project)
    assert len(_revisions(project, "secrets")) == 1

    _conflict_on_regen(monkeypatch)
    removed = run_aegis_command(
        "remove", "secrets", "--project-path", str(project), "--yes"
    )
    assert "--finish" in removed.stdout + removed.stderr
    assert _revisions(project, "remove_secrets") == []
    monkeypatch.undo()
    _finish(project)
    assert len(_revisions(project, "remove_secrets")) == 1


def test_a_plugin_with_tables_writes_none_past_a_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``aegis add <plugin>``'s migration tail is held as a service's is,
    named in the record ``--finish`` reads."""
    import json

    from aegis.core import migration_generator
    from aegis.core.manual_updater import PENDING_ADD

    _git(tmp_path, "init", "-q")
    (tmp_path / SHARED).parent.mkdir(parents=True)
    (tmp_path / SHARED).write_text(MARKERS)
    written: list[object] = []
    monkeypatch.setattr(
        migration_generator,
        "generate_plugin_migrations",
        lambda *a, **k: written.append(a) or [],
    )
    updater = ManualUpdater.__new__(ManualUpdater)
    updater.project_path = tmp_path

    class Spec:
        name = "ledger"
        migrations = ("ledger",)

    held = updater.write_schema_or_hold([], plugins=[Spec])

    assert held and written == []
    from aegis.core.copier_updater import pending_path

    record = json.loads(pending_path(tmp_path, PENDING_ADD).read_text())
    assert record["plugins"] == ["ledger"]


def _marked(tmp_path: Path) -> ManualUpdater:
    """An updater on a repo whose shared file holds a conflict."""
    _git(tmp_path, "init", "-q")
    (tmp_path / SHARED).parent.mkdir(parents=True)
    (tmp_path / SHARED).write_text(MARKERS)
    updater = ManualUpdater.__new__(ManualUpdater)
    updater.project_path = tmp_path
    return updater


def test_a_second_hold_keeps_the_first(tmp_path: Path) -> None:
    """``--finish`` writes everything held since the last one, not only
    the latest: an add held, then a remove held, finishes both."""
    import json

    from aegis.core.copier_updater import pending_path
    from aegis.core.manual_updater import PENDING_ADD

    updater = _marked(tmp_path)
    updater.write_schema_or_hold(["blog"], backup_tag="tag-1")
    updater.write_schema_or_hold([], drops=["secrets"])

    record = json.loads(pending_path(tmp_path, PENDING_ADD).read_text())
    assert (record["services"], record["drops"]) == (["blog"], ["secrets"])
    assert record["backup_tag"] == "tag-1"


def test_a_held_add_is_done_not_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its files are in and ``--finish`` is pending: what to resolve is
    said, and nothing reads it as a failed install."""
    updater = _marked(tmp_path)
    monkeypatch.setattr(
        ManualUpdater,
        "add_component",
        lambda *_, **__: UpdateResult(component="blog", success=True),
    )

    result = updater.add_service("blog", run_post_gen=False)

    assert result.success and result.held and "--finish" in result.held
