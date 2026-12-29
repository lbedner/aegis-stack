"""No migration from the host while the project's containers hold its SQLite file.

The dev stack bind-mounts ``data/app.db``. Migrating it from the host left
the webserver's and scheduler's open connections reading a torn view
through Docker Desktop's file sharing ("database disk image is malformed")
until they restarted. The file was fine; every page errored anyway.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from aegis.core import post_gen_tasks
from tests._git import git, repo
from tests.cli._project import answers_only, changes_asked, run_on


def _docker_says(
    monkeypatch: pytest.MonkeyPatch, stdout: str = "", code: int = 0
) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(cmd: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, code, stdout, "")

    monkeypatch.setattr(post_gen_tasks.subprocess, "run", run)
    return calls


@pytest.fixture
def sqlite_project(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    (tmp_path / "data/app.db").write_bytes(b"")
    (tmp_path / "alembic").mkdir()
    (tmp_path / "alembic/alembic.ini").write_text("[alembic]\n")
    return tmp_path


@pytest.mark.parametrize(
    ("stdout", "code", "held"),
    [
        ("3f2a1b\n", 0, True),
        ("", 0, False),
        # Docker is there and not running, or the project has no compose file.
        ("3f2a1b\n", 1, False),
    ],
)
def test_the_stack_holds_it_while_a_container_runs(
    sqlite_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    stdout: str,
    code: int,
    held: bool,
) -> None:
    _docker_says(monkeypatch, stdout, code)
    assert post_gen_tasks.stack_holds_sqlite(sqlite_project) is held


def test_without_docker_nothing_holds_it(
    sqlite_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(sqlite_project))
    assert not post_gen_tasks.stack_holds_sqlite(sqlite_project)


def test_without_a_sqlite_file_docker_is_not_asked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _docker_says(monkeypatch, "3f2a1b\n")
    assert not post_gen_tasks.stack_holds_sqlite(tmp_path)
    assert calls == []


def test_migrations_refuse_while_the_stack_holds_it(
    sqlite_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _docker_says(monkeypatch, "3f2a1b\n")

    assert not post_gen_tasks.run_migrations(sqlite_project, include_migrations=True)
    assert all(cmd[0] == "docker" for cmd in calls), calls


@pytest.mark.parametrize(
    ("there", "command", "part", "refused"),
    [
        (["database"], "add-service", "auth", True),
        (["database"], "add", "secrets", True),
        (["database"], "add", "scheduler[sqlite]", True),
        # None of these has a table of its own.
        (["database"], "add", "redis", False),
        (["database"], "add", "scheduler", False),
        (["database", "auth"], "remove-service", "auth", True),
        (["database", "scheduler"], "remove", "scheduler", True),
        (["redis"], "remove", "redis", False),
    ],
)
def test_a_command_that_migrates_is_refused_before_it_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    there: list[str],
    command: str,
    part: str,
    refused: bool,
) -> None:
    answers = {f"include_{part}": True for part in there}
    project = repo(answers_only(tmp_path, database_engine="sqlite", **answers))
    monkeypatch.setattr("aegis.cli.validation.stack_holds_sqlite", lambda _path: True)
    changed = changes_asked(monkeypatch)

    result = run_on(project, command, part)

    said = result.stdout + result.stderr
    assert (result.returncode, "make stop" in said) == (int(refused), refused), said
    assert bool(changed) is not refused
    if refused:
        assert git(project, "status", "--porcelain") == ""
