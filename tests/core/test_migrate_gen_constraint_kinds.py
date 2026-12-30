"""What a generated revision keeps of the difference, and what signs it.

``_additive`` drops a constraint the database already has under another
name, and decided "already has" by column set alone - indexes, unique
constraints and foreign keys pooled together. Every finance
``owner_user_id`` carries an index, so the foreign key auth adds on that
same column read as present and was dropped: adding auth to an existing
finance project left all of its owner columns without a key (#1217).
"""

import os
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import ops

from tests.core._compose import render

OWNER_KEY = ops.CreateForeignKeyOp(
    "fk_ledger_owner_user_id_user", "ledger", "user", ["owner_user_id"], ["id"]
)


@pytest.fixture(scope="module")
def generator() -> dict[str, Any]:
    """``migrate_gen``'s own functions, rendered and run in isolation."""
    source = render("app/cli/migrate_gen.py.jinja", include_database=True)
    start = source.index("def _reflected_column_sets(")
    namespace: dict[str, Any] = {
        "Any": Any,
        "inspect": sa.inspect,
        "text": sa.text,
        "TextClause": sa.TextClause,
        "Connection": sa.Connection,
        "os": os,
        "ops": ops,
        # Its keys stay within one database: no revision's to keep for it
        # (``migrate_sqlite.kept_by_a_revision`` is for keys across schemas).
        "kept_by_a_revision": lambda _op, _versions: False,
        "VERSIONS": None,
    }
    exec(source[start : source.index("def _prune(")], namespace)  # noqa: S102
    return namespace


@pytest.mark.parametrize(
    ("owner", "also", "op", "kept"),
    [
        # An index on the column is not a key on it.
        ("INTEGER", "CREATE INDEX ix ON ledger (owner_user_id)", OWNER_KEY, True),
        ("INTEGER REFERENCES user (id)", None, OWNER_KEY, False),
        (
            "INTEGER",
            "CREATE INDEX ix ON ledger (owner_user_id)",
            ops.CreateIndexOp("ix_again", "ledger", ["owner_user_id"]),
            False,
        ),
        ("INTEGER", None, ops.DropColumnOp("ledger", "owner_user_id"), False),
    ],
)
def test_only_what_the_database_lacks_of_that_kind_is_kept(
    generator: dict[str, Any],
    conn: sa.Connection,
    owner: str,
    also: str | None,
    op: ops.MigrateOperation,
    kept: bool,
) -> None:
    conn.exec_driver_sql("CREATE TABLE user (id INTEGER PRIMARY KEY)")
    conn.exec_driver_sql(f"CREATE TABLE ledger (id INTEGER, owner_user_id {owner})")
    if also:
        conn.exec_driver_sql(also)

    assert generator["_additive"](op, conn) is kept


def test_a_new_table_and_its_indexes_tolerate_ones_already_there(
    generator: dict[str, Any], conn: sa.Connection
) -> None:
    """Startup may have built the table already (schema recovery, a plugin's
    ``create_all``), or a Postgres volume outlived the project: created again
    it killed the revision before it was stamped (#1902). Under
    ``render_as_batch`` the new table's indexes sit in a batch of their own.

    An index on a table that was there stays plain: its batch may rebuild the
    table, and the rebuild's ``create_index`` takes no ``if_not_exists``."""
    table = ops.CreateTableOp("shelf", [sa.Column("name", sa.String())])
    new = ops.CreateIndexOp("ix_shelf_name", "shelf", ["name"])
    old = ops.CreateIndexOp("ix_ledger_id", "ledger", ["id"])

    assert generator["_additive"](table, conn) is True
    generator["_tolerate_built_indexes"](
        [table, ops.ModifyTableOps("shelf", [new]), ops.ModifyTableOps("ledger", [old])]
    )

    assert [op.if_not_exists for op in (table, new, old)] == [True, True, None]


@pytest.mark.parametrize(
    ("schema", "table"),
    [({}, "child"), ({"source_schema": "finance"}, "finance.child")],
)
def test_a_new_foreign_key_signs_its_revision(
    generator: dict[str, Any], schema: dict[str, str], table: str
) -> None:
    """Startup stamps a database that has the object a revision is signed by.
    Alembic keeps a key's schema in ``kw``; read as an attribute, the revision
    was never written."""
    key = ops.CreateForeignKeyOp(
        "fk", "child", "parent", ["parent_id"], ["id"], **schema
    )
    assert generator["_signature"]([key]) == ("foreign_key", table, "parent_id")
