"""``aegis add-service``: the revisions it writes, the database it migrates, and
what it leaves alone for a service that keeps no tables."""

import ast
import shutil
import sqlite3
from pathlib import Path

import pytest

from tests.cli._project import CARDS, MODALS, done_on
from tests.cli.conftest import ProjectFactory
from tests.cli.test_utils import run_project_command

pytestmark = pytest.mark.slow

NO_VENV = {"VIRTUAL_ENV": "", "UV_PYTHON": ""}


def _signature(revision: Path) -> tuple[str, ...]:
    """The object whose being there proves ``revision`` ran."""
    [value] = [
        node.value
        for node in ast.parse(revision.read_text()).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "aegis_stamp_signature"
    ]
    return tuple(ast.literal_eval(value))


def test_auth_brings_its_database_its_revision_and_its_files(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base")
    brought = [
        "alembic/alembic.ini",
        "alembic/env.py",
        f"{CARDS}/database_card.py",
        f"{MODALS}/database_modal/__init__.py",
        f"{CARDS}/auth_card.py",
        f"{MODALS}/auth_modal.py",
        ".claude/skills/protect-an-endpoint/SKILL.md",
    ]
    assert not [path for path in brought if (project / path).exists()]

    done_on(project, "add-service", "auth")

    assert [path for path in brought if not (project / path).exists()] == []
    # What the startup hook looks for before it stamps a database that has
    # the tables already, instead of replaying the revision and failing.
    kind, table = _signature(project / "alembic/versions/001_auth.py")[:2]
    assert (kind, table.split(".")[-1]) == ("table", "user")


def test_ai_on_sqlite_starts_with_its_catalog_and_an_agent(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base")
    # A copied environment's links are only valid where it was made.
    shutil.rmtree(project / ".venv", ignore_errors=True)

    done_on(project, "add-service", "ai[sqlite]")

    assert len(list((project / "alembic/versions").glob("*_ai.py"))) == 1
    with sqlite3.connect(project / "data/app.db") as db:
        assert ("assistant",) in db.execute("SELECT slug FROM agent").fetchall()
        assert db.execute("SELECT COUNT(*) FROM llm_org").fetchone()[0] > 0


@pytest.mark.parametrize(
    ("stack", "command", "part"),
    [
        ("base", "add-service", "comms"),
        ("base", "add-service", "ai[memory,pydantic-ai,openai]"),
        # An empty ``alembic/`` beside the database's own models fails the
        # project's revision check (aegis-stack#1424).
        ("base_with_database", "add", "scheduler"),
    ],
)
def test_a_part_with_no_tables_brings_no_migrations(
    project_factory: ProjectFactory, stack: str, command: str, part: str
) -> None:
    project = project_factory(stack)

    said = "\n".join(done_on(project, command, part))

    assert not (project / "alembic").exists()
    for step in ("Bootstrapping alembic", "Applying database", "Generated migration"):
        assert step not in said
    if part.startswith("ai["):
        # Without its line in this shared file, the new card opens nothing.
        registry = project / "app/components/frontend/dashboard/modal_registry.py"
        assert '"service_ai": AIDetailDialog' in registry.read_text()


def test_auth_takes_over_the_rows_a_finance_project_already_has(
    project_factory: ProjectFactory,
) -> None:
    """Finance alone keeps its insights under owner 0. Auth, added later,
    makes that a key to ``user``, so user 0 has to be there first. Found on
    an install with 154 such rows."""
    project = project_factory("finance_with_database")
    versions = project / "alembic/versions"
    before = set(versions.glob("*.py"))
    shutil.rmtree(project / ".venv", ignore_errors=True)
    for command in (
        ["uv", "sync"],
        ["uv", "run", "alembic", "-c", "alembic/alembic.ini", "upgrade", "head"],
    ):
        ran = run_project_command(command, project, timeout=600, env_overrides=NO_VENV)
        assert ran.success, ran.stdout[-800:] + ran.stderr[-800:]
    with sqlite3.connect(project / "data/app.db") as db:
        db.execute(
            "INSERT INTO finance_insight (owner_user_id, insight_type, severity,"
            " title, dedup_key, data, status, is_read, metadata, created_at,"
            " updated_at) VALUES (0, 'fee', 'info', 'A fee worth avoiding',"
            " 'seeded-1', '{}', 'new', 0, '{}', CURRENT_TIMESTAMP,"
            " CURRENT_TIMESTAMP)"
        )

    done_on(project, "add-service", "auth")

    # The orders SQLite does not check, as it copies the rows it has into the
    # new table unread; Postgres does, on ADD CONSTRAINT.
    added = {
        path.stem.split("_", 1)[1]: path for path in set(versions.glob("*.py")) - before
    }
    assert added["auth"].name < added["finance_auth_link"].name
    link = added["finance_auth_link"].read_text()
    keys = [
        link.index(text)
        for text in ("create_foreign_key", "ForeignKeyConstraint")
        if text in link
    ]
    assert link.index("standalone@finance.local") < min(keys)

    with sqlite3.connect(project / "data/app.db") as db:
        assert db.execute(
            "SELECT owner_user_id FROM finance_insight WHERE dedup_key = 'seeded-1'"
        ).fetchall() == [(0,)]
        assert db.execute("SELECT id FROM user WHERE id = 0").fetchall() == [(0,)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        # Every owner column has its key, as generated with both (#1217).
        owned = {
            table
            for (table,) in db.execute(
                "SELECT name FROM sqlite_master"
                " WHERE type = 'table' AND name LIKE 'finance%'"
            ).fetchall()
            if "owner_user_id"
            in [column[1] for column in db.execute(f"PRAGMA table_info('{table}')")]
        }
        linked = {
            table
            for table in owned
            for key in db.execute(f"PRAGMA foreign_key_list('{table}')")
            if (key[2], key[3]) == ("user", "owner_user_id")
        }
    assert owned
    assert owned - linked == set()
