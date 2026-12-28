"""A column added to a table that already has rows needs a value for them.

The generator derives revisions by diffing the models against a scratch
database that is empty by construction, and every database the revision
then runs on is not. These are the fast checks for that gap; the end-to-end
proof is the published-release pair in the upgrade matrix, which is slow
and needs the network, so it never runs on a pull request.
"""

from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import ops

from aegis.core.migration_generator import _prepend_to_upgrade
from tests.core._compose import render
from tests.core._data_after import run_data_after


@pytest.fixture
def backfill() -> dict[str, Any]:
    """The project's ``migrate_backfill``, past its imports: it works on
    alembic ops, and only its imports need a project."""
    source = render("app/cli/migrate_backfill.py.jinja", include_database=True)
    namespace: dict[str, Any] = {
        "Any": Any,
        "text": sa.text,
        "os": os,
        "ops": ops,
        "DefaultClause": sa.DefaultClause,
        # No project models here, so a JSON field's factory is never found.
        "SQLModel": SimpleNamespace(_sa_registry=SimpleNamespace(mappers=[])),
    }
    exec(source[source.index("def _env_set(") :], namespace)  # noqa: S102
    return namespace


def _required(**given: Any) -> ops.AddColumnOp:
    column = sa.Column("voice", sa.String(), nullable=False, **given)
    return ops.AddColumnOp("voice_profile", column)


@pytest.mark.parametrize(
    ("default", "written"),
    [
        # Postgres refuses ``DEFAULT 1`` on a boolean; both engines read this.
        (True, "true"),
        ("chat", "'chat'"),
        ("it's", "'it''s'"),
    ],
)
def test_the_models_default_becomes_a_server_default(
    backfill: dict[str, Any], default: object, written: str
) -> None:
    """SQLModel's default is Python-side: the database never sees it. It is
    read from a copy, which autogenerate takes of every column it renders
    and a bare ``text()`` does not survive."""
    op = _required(default=default)

    backfill["backfill_not_null"](op)

    server_default = op.column._copy().server_default
    assert isinstance(server_default, sa.DefaultClause)
    assert str(server_default.arg) == written


def test_a_nullable_column_is_left_alone(backfill: dict[str, Any]) -> None:
    op = ops.AddColumnOp("voice_profile", sa.Column("note", sa.String(), default="x"))
    backfill["backfill_not_null"](op)
    assert op.column.server_default is None


def test_a_required_column_with_no_default_is_refused_by_name(
    backfill: dict[str, Any],
) -> None:
    """Stopping here beats inventing a value and failing inside alembic on
    someone's data."""
    with pytest.raises(SystemExit, match=r"^voice_profile\.voice is NOT NULL"):
        backfill["backfill_not_null"](_required())


def test_a_cleared_table_takes_the_column_anyway(backfill: dict[str, Any]) -> None:
    """The caller empties it first, so there are no rows to fail on."""
    backfill["CLEARED_TABLES"].add("voice_profile")
    op = _required()
    backfill["backfill_not_null"](op)
    assert op.column.server_default is None
    assert op.column.nullable is False


def test_a_column_its_service_fills_goes_in_nullable(backfill: dict[str, Any]) -> None:
    """A service's ``data_after`` fills it (#2329), and it is recorded to be
    made required after."""
    backfill["FILLING"] = True
    op = _required()
    column = op.column

    backfill["backfill_not_null"](op)

    assert op.column.nullable is True
    assert column.nullable is False  # the model's own column is untouched
    assert backfill["FILLED"] == [("voice_profile", None, "voice")]


@pytest.mark.parametrize("exists", [True, False])
def test_a_table_is_cleared_before_the_revisions_ddl(exists: bool) -> None:
    """Where it exists: the same revision creates it in a fresh project.
    SQLite refuses the column on a table that still has a row."""
    column = 'sa.Column("org_id", sa.Integer(), nullable=False)'
    ddl = "add_column" if exists else "create_table"
    revision = f'def upgrade() -> None:\n    op.{ddl}("llm", {column})\n'
    out = _prepend_to_upgrade("004_ai.py", revision, ["llm"])

    with sa.create_engine("sqlite://").begin() as conn:
        if exists:
            conn.execute(sa.text("CREATE TABLE llm (id INTEGER)"))
            conn.execute(sa.text("INSERT INTO llm VALUES (1)"))
        run_data_after(conn, out.removeprefix("def upgrade() -> None:\n"))
        names = [each["name"] for each in sa.inspect(conn).get_columns("llm")]
        assert "org_id" in names
        assert conn.scalar(sa.text("SELECT count(*) FROM llm")) == 0
