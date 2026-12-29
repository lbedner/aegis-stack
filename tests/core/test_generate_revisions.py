"""Revisions are written by the project's own generator, in its venv."""

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis.core import migration_generator
from aegis.core.migration_generator import (
    ALEMBIC_PIN,
    DATABASE_OWN,
    MigrationGenerationError,
    ServiceMigrationSpec,
    _pin_alembic,
    generate_drop_revision,
    generate_plugin_migrations,
    generate_revisions,
)
from tests._files import read_tree, write_tree
from tests._plugins import plugin
from tests.core._compose import render

EMPTY = "def upgrade() -> None:\n    pass\n\n\ndef downgrade() -> None:\n    pass\n"


class Ran(SimpleNamespace):
    """One run of the project's generator."""

    cmd: list[str]
    env: dict[str, str]


@pytest.fixture
def formatted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    files: list[str] = []
    monkeypatch.setattr(
        migration_generator, "ruff_fix_files", lambda _, new: not files.extend(new)
    )
    return files


@pytest.fixture
def runs(
    tmp_path: Path, formatted: list[str], monkeypatch: pytest.MonkeyPatch
) -> Callable[..., list[Ran]]:
    """``runs("001_auth.py", stderr="")``: what the generator will write, or
    die of; each run of it is then in the list handed back."""
    versions = tmp_path / "alembic/versions"
    versions.mkdir(parents=True)

    def generator(*writes: str, stderr: str = "") -> list[Ran]:
        ran: list[Ran] = []

        def run(cmd: list[str], *, env: dict[str, str], **_: object) -> SimpleNamespace:
            ran.append(Ran(cmd=cmd, env=env))
            write_tree(versions, dict.fromkeys(writes, EMPTY))
            return SimpleNamespace(returncode=bool(stderr), stderr=stderr, stdout="")

        monkeypatch.setattr(migration_generator.subprocess, "run", run)
        return ran

    return generator


Runs = Callable[..., list[Ran]]


@pytest.mark.parametrize(
    ("generate", "ran"),
    [
        (
            lambda project: generate_revisions(
                project, ["auth", "blog"], python_version="3.13"
            ),
            ["--python", "3.13", "python", "-m", "app.cli.migrate_gen", "auth", "blog"],
        ),
        (
            lambda project: generate_drop_revision(project, "remove_blog"),
            ["python", "-m", "app.cli.migrate_drop", "remove_blog"],
        ),
    ],
)
def test_it_runs_in_the_projects_venv(
    tmp_path: Path,
    runs: Runs,
    formatted: list[str],
    monkeypatch: pytest.MonkeyPatch,
    generate: Callable[[Path], list[Path]],
    ran: list[str],
) -> None:
    """Aegis's own interpreter must not reach the project's resolve. What
    comes back is what this run wrote, formatted: it lands after the command's
    format pass."""
    monkeypatch.setenv("UV_PYTHON", "3.11")
    monkeypatch.setenv("VIRTUAL_ENV", "/aegis/.venv")
    write_tree(tmp_path / "alembic/versions", {"001_old.py": EMPTY})
    calls = runs("002_new.py")

    written = generate(tmp_path)

    [call] = calls
    assert call.cmd == ["uv", "run", "--project", str(tmp_path), *ran]
    assert not {"UV_PYTHON", "VIRTUAL_ENV"} & call.env.keys()
    assert written == [tmp_path / "alembic/versions/002_new.py"]
    assert formatted == [str(path) for path in written]


def test_with_nothing_to_write_it_does_not_run(tmp_path: Path, runs: Runs) -> None:
    ran = runs()
    assert generate_revisions(tmp_path, []) == ran == []


def test_it_is_told_whose_data_fills_a_required_column(
    tmp_path: Path, runs: Runs
) -> None:
    """Those columns go in nullable first (#2329): required at once, one is
    refused by a table that has rows."""
    fills = ServiceMigrationSpec(
        service_name="crawler", description="Crawls", data_after="    fill()\n"
    )
    ran = runs("002_crawler.py")

    generate_revisions(tmp_path, ["blog", "crawler"], specs={"crawler": fills})
    generate_revisions(tmp_path, ["blog"])

    told = [call.env.get("AEGIS_FILLED_SERVICES") for call in ran]
    assert told == ["crawler", None]


def test_a_plugins_revision(tmp_path: Path, runs: Runs) -> None:
    """Its tables can point at the database component's own (a key into
    ``stored_object``), so that component's come first. Its ``data_body`` puts
    in the rows a new key points at. Added again, it gets back what its
    removal exported; a service never asks for that."""
    ran = runs("002_crawler.py")
    body = "    op.execute('INSERT INTO stored_object SELECT 1')"
    table = ServiceMigrationSpec(
        service_name="crawler", description="Crawls", data_body=body
    )

    [written] = generate_plugin_migrations(tmp_path, plugin("x", migrations=[table]))
    upgrade = written.read_text().split("def downgrade")[0]
    generate_revisions(tmp_path, ["blog"])

    plugins, services = ran
    assert plugins.cmd[-4:] == [*DATABASE_OWN, "crawler"]
    assert "AEGIS_RESTORE_DATA" in plugins.env.keys() - services.env.keys()
    assert body in upgrade


@pytest.mark.parametrize(
    ("there", "writes", "name", "after"),
    [
        # In the revision the service got; in one of its own where the models
        # had nothing to add for it; and only once.
        ([], ["001_finance_auth_link.py"], "001_finance_auth_link.py", None),
        (["001_auth.py", "002_finance.py"], [], "003_finance_auth_link.py", "002"),
        (["001_finance_auth_link.py"], [], None, None),
    ],
)
def test_a_services_data_has_a_revision(
    tmp_path: Path,
    runs: Runs,
    there: list[str],
    writes: list[str],
    name: str | None,
    after: str | None,
) -> None:
    """The models can derive every table and no row (#1110)."""
    versions = tmp_path / "alembic/versions"
    write_tree(versions, dict.fromkeys(there, EMPTY))
    runs(*writes)

    written = generate_revisions(tmp_path, ["finance_auth_link"])

    assert [path.name for path in written] == ([name] if name else [])
    for path in written:
        upgrade, downgrade, _ = path.read_text().partition("def downgrade")
        assert "standalone@finance.local" in upgrade and downgrade
        if after:
            assert f"down_revision = '{after}'" in upgrade
            assert f"\nrevision = '{path.name[:3]}'" in upgrade


def test_a_service_with_no_data_gets_no_revision_for_it(
    tmp_path: Path, runs: Runs
) -> None:
    runs()
    assert generate_revisions(tmp_path, ["blog"]) == []
    assert read_tree(tmp_path) == {}


@pytest.mark.parametrize(
    ("stderr", "revision"),
    [
        ("ImportError: no module named plaid", None),
        (
            '  File "/app/.venv/lib/alembic/runtime/migration.py", line 623, in run\n'
            '  File "/app/alembic/versions/009_seed.py", line 41, in upgrade\n'
            "sqlalchemy.exc.NoResultFound: No row was found\n",
            "009_seed.py",
        ),
    ],
)
def test_a_failure_says_why(
    tmp_path: Path, runs: Runs, stderr: str, revision: str | None
) -> None:
    """The project's revisions are replayed onto an empty scratch database,
    where one that needs rows dies of a message that says neither. It is said
    last, where the end of the output is read."""
    runs(stderr=stderr)
    with pytest.raises(MigrationGenerationError) as failed:
        generate_revisions(tmp_path, ["insights"])
    said = str(failed.value)
    assert stderr in said
    hint = said.rpartition(stderr)[2]
    assert (revision or "") in hint and ("scratch" in hint) is bool(revision)


class TestTheAlembicPin:
    @pytest.mark.parametrize(
        ("migrations", "dependencies", "pins"),
        [
            ([{"service_name": "crawler"}], [], 1),
            ([], [], 0),
            # The plugin names it itself.
            ([{"service_name": "crawler"}], ["alembic>=1.13"], 0),
        ],
    )
    def test_a_plugin_with_migrations_brings_it(
        self, migrations: list[dict[str, str]], dependencies: list[str], pins: int
    ) -> None:
        """Written only after the render, every later one took pyproject for
        edited by hand, and merged it."""
        entry = {"name": "x", "pyproject_deps": dependencies, "migrations": migrations}
        text = render("pyproject.toml.jinja", _plugins=[entry])
        assert text.count(ALEMBIC_PIN) == pins

    @pytest.mark.parametrize(
        "dependencies",
        [
            ['"fastapi"'],
            # The list was read up to its first ``]``, the one in the extra.
            ['"uvicorn[standard]>=0.30"', f'"{ALEMBIC_PIN}"'],
        ],
    )
    def test_it_is_written_once(self, tmp_path: Path, dependencies: list[str]) -> None:
        listed = "".join(f"    {each},\n" for each in dependencies)
        # Every database project names alembic in its tasks. Only the
        # dependencies say whether it is installed.
        task = '[tool.poe.tasks.migrate]\ncmd = "uv run alembic upgrade head"\n'
        text = f"[project]\ndependencies = [\n{listed}]\n\n{task}"
        write_tree(tmp_path, {"pyproject.toml": text})
        for _ in range(2):
            _pin_alembic(tmp_path)
        assert (tmp_path / "pyproject.toml").read_text().count(ALEMBIC_PIN) == 1
