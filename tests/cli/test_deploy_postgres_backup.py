"""A Postgres stack's deploy backup and its rollback, the shell run for real.

``docker`` is a script on the PATH that runs what compose would run in the
containers right here. The tests marked ``postgres`` need a server
on localhost:5432 (the slow suites have one).
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

from aegis.commands import deploy as deploy_mod
from aegis.commands import deploy_backup
from aegis.commands.deploy import _create_backup, _rollback_to_backup
from aegis.i18n import t

from .conftest import POSTGRES_TEST_PASSWORD

DB = "aegis-rollback-test"
DOCKER = """\
#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
while [ $# -gt 0 ]; do
  case "$1" in
    exec) shift 3; exec "$@" ;;
    run) while [ "$1" != webserver ]; do shift; done; shift; exec sh "$@" ;;
    ps) echo running; exit 0 ;;
    config) echo webserver; echo postgres; exit 0 ;;
    up|down) exit 0 ;;
  esac
  shift
done
"""
BEFORE = """
CREATE TABLE note (id int PRIMARY KEY, body text);
INSERT INTO note VALUES (1, 'before the deploy');
CREATE SCHEMA finance;
CREATE TABLE finance.account (id int PRIMARY KEY, name text);
INSERT INTO finance.account VALUES (1, 'checking');
"""
BAD_DEPLOY = """
UPDATE note SET body = 'changed by the deploy';
INSERT INTO note VALUES (2, 'added by the deploy');
ALTER TABLE finance.account ADD COLUMN added int;
CREATE TABLE finance.added (note_id int REFERENCES public.note (id));
"""


def _bash(host: str, user: str, command: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", command], capture_output=True, text=True)


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The deploy directory of a server whose commands run on this machine."""
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    monkeypatch.setenv("PATH", f"{docker.parent}:{os.environ['PATH']}")
    monkeypatch.setenv("DOCKER_LOG", str(tmp_path / "docker.log"))
    monkeypatch.setenv("POSTGRES_USER", "postgres")
    monkeypatch.setenv("POSTGRES_DB", DB)
    monkeypatch.setattr(deploy_mod, "_run_remote", _bash)
    monkeypatch.setattr(deploy_mod, "_run_remote_capture", _bash)
    store = tmp_path / "store"
    store.mkdir()
    (store / "upload.txt").write_text("OLD\n")
    monkeypatch.setattr(deploy_backup, "STORAGE_ROOT", str(store))
    app = tmp_path / "srv"
    app.mkdir()
    (app / "main.py").write_text("OLD\n")
    return app


def _backup(server: Path) -> Path:
    timestamp = _create_backup("h", "u", str(server))
    assert timestamp
    return server / "backups" / timestamp


def _roll_back(server: Path, backup: Path) -> bool:
    return _rollback_to_backup("h", "u", str(server), backup.name, keep=[])


def _asked(server: Path) -> str:
    """Every ``docker`` command the server was sent."""
    return (server.parent / "docker.log").read_text()


def _in_container(server: Path, client: str, does: str) -> None:
    """A Postgres ``client`` in the container that ``does`` this instead."""
    fake = server.parent / "bin" / client
    fake.write_text(f"#!/bin/sh\n{does}\n")
    fake.chmod(0o755)


def test_a_dump_that_failed_leaves_no_file_to_roll_back_to(server: Path) -> None:
    _in_container(server, "pg_dump", "echo 'CREATE TABLE half ('; exit 1")
    assert not (_backup(server) / "db_backup.sql").exists()


def test_a_dump_cut_short_is_refused_before_anything_stops(
    server: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One from before a failed dump was removed."""
    _in_container(server, "pg_dump", "echo '-- PostgreSQL database dump'")
    backup = _backup(server)
    (server / "main.py").write_text("NEWER\n")

    assert not _roll_back(server, backup)

    assert t("deploy.rollback_dump_partial", timestamp=backup.name) in (
        capsys.readouterr().err
    )
    assert " down " not in _asked(server)
    assert (server / "main.py").read_text() == "NEWER\n"


def test_a_backup_with_no_database_rolls_back_and_starts_again(
    server: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Restoring a snapshot it does not have failed the rollback once the
    services were stopped, and left them so."""
    timestamp = _create_backup("h", "u", str(server), include_db=False)
    assert timestamp
    (server / "main.py").write_text("NEWER\n")

    assert _roll_back(server, server / "backups" / timestamp)

    assert (server / "main.py").read_text() == "OLD\n"
    assert "up -d --build" in _asked(server).splitlines()[-1]
    assert "psql" not in _asked(server)
    warning = t("deploy.rollback_no_dump", timestamp=timestamp)
    assert warning in capsys.readouterr().out


@pytest.mark.parametrize("broken", ["code", "database", "store", None])
def test_a_step_that_fails_is_the_last_and_the_services_start_again(
    server: Path, monkeypatch: pytest.MonkeyPatch, broken: str | None
) -> None:
    """The database goes before the stored files: one left as it was has rows
    for uploads the backup does not hold."""
    _in_container(server, "pg_dump", "echo '-- PostgreSQL database dump complete'")
    backup = _backup(server)
    store = server.parent / "store"
    (store / "upload.txt").unlink()
    (store / "since.txt").write_text("NEWER\n")
    for client in ("pg_isready", "dropdb", "createdb"):
        _in_container(server, client, "exit 0")
    _in_container(server, "psql", "exit 3" if broken == "database" else "exit 0")
    if broken == "code":
        _in_container(server, "rsync", "exit 23")
    if broken == "store":
        archive = backup / "storage.tar.gz"
        archive.write_bytes(archive.read_bytes()[:40])

    assert _roll_back(server, backup) is (broken is None)

    kept = "upload.txt" if broken is None else "since.txt"
    assert [f.name for f in store.iterdir()] == [kept]
    asked = _asked(server)
    assert ("dropdb" in asked) is (broken != "code")
    assert "up -d --build" in asked.splitlines()[-1]


def test_only_the_newest_backups_are_kept(server: Path) -> None:
    """And nothing but backups is ever removed."""
    backups = server / "backups"
    for age, name in enumerate(
        ["2026-01-03_000000", "lost+found", "2026-01-02_000000", "2026-01-01_000000"]
    ):
        (backups / name).mkdir(parents=True)
        os.utime(backups / name, (1_000_000 - age, 1_000_000 - age))

    new = _create_backup("h", "u", str(server), include_db=False, keep_count=2)

    assert {b.name for b in backups.iterdir()} == {
        new,
        "2026-01-03_000000",
        "lost+found",
    }


def _sql(statements: str, db: str = DB) -> str:
    done = subprocess.run(
        ["psql", "-XqAt", "-v", "ON_ERROR_STOP=1", "-d", db],
        input=statements,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def _whole_database() -> list[str]:
    """Its dump, less the lines that differ on every run."""
    dump = subprocess.run(["pg_dump", DB], capture_output=True, text=True, check=True)
    return [line for line in dump.stdout.splitlines() if not line.startswith("\\")]


def _databases() -> set[str]:
    return set(_sql("SELECT datname FROM pg_database", "postgres").split())


@pytest.fixture
def database(server: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for name, value in {
        "PGHOST": "localhost",
        "PGUSER": "postgres",
        "PGPASSWORD": POSTGRES_TEST_PASSWORD,
    }.items():
        monkeypatch.setenv(name, value)
    if subprocess.run(["pg_isready", "-q"], capture_output=True).returncode:
        pytest.skip("PostgreSQL not available on localhost:5432")
    _sql(f'DROP DATABASE IF EXISTS "{DB}"', "postgres")
    _sql(f'CREATE DATABASE "{DB}"', "postgres")
    yield
    _sql(f'DROP DATABASE IF EXISTS "{DB}"', "postgres")


@pytest.mark.slow
@pytest.mark.postgres
@pytest.mark.xdist_group("db-runtime-postgres")
@pytest.mark.usefixtures("database")
class TestTheDatabaseComesBack:
    def test_as_it_was_backed_up_and_nothing_since(self, server: Path) -> None:
        _sql(BEFORE)
        before, others = _whole_database(), _databases()
        backup = _backup(server)
        _sql(BAD_DEPLOY)

        assert _roll_back(server, backup)

        assert _whole_database() == before
        assert _databases() == others

    def test_a_restore_that_fails_changes_nothing_and_says_so(
        self, server: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The services start again all the same: the site stays up."""
        _sql(BEFORE)
        backup = _backup(server)
        dump = backup / "db_backup.sql"
        dump.write_text("SELECT no_such_function();\n" + dump.read_text())
        _sql(BAD_DEPLOY)
        deployed, others = _whole_database(), _databases()

        assert not _roll_back(server, backup)

        assert "no_such_function" in capsys.readouterr().err
        assert _whole_database() == deployed
        assert _databases() == others
        assert "up -d --build" in _asked(server).splitlines()[-1]
