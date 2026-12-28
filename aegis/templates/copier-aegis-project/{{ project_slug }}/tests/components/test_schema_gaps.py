"""What the code's models expect that the database lacks (aegis-stack#1789).

A rolling deploy brings the database up to the new code before anything
restarts on it, by running the webserver's own boot step from the new
image. That step logs a failed migration and carries on, as a boot must:
so the deploy asks ``schema_gaps`` afterwards, and restarts nothing onto
a gap.
"""

import pytest
from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine
from sqlmodel import SQLModel

from app.components.backend.startup.database_init import schema_gaps
from app.components.backend.startup.schema_recovery import (
    _create_missing_tables,
    _SchemaFacts,
    _signature_satisfied,
)


def _expected() -> MetaData:
    """The code's models: two tables, one with a column the database
    has not been given."""
    metadata = MetaData()
    Table(
        "ledger",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("key", String),
    )
    Table("payee", metadata, Column("id", Integer, primary_key=True))
    return metadata


def test_a_database_with_everything_has_no_gap() -> None:
    engine = create_engine("sqlite://")
    _expected().create_all(engine)
    assert schema_gaps(engine, _expected()) == {}


def test_a_missing_column_and_a_missing_table_are_named() -> None:
    engine = create_engine("sqlite://")
    behind = MetaData()
    Table("ledger", behind, Column("id", Integer, primary_key=True))
    behind.create_all(engine)
    assert schema_gaps(engine, _expected()) == {"ledger": {"key"}, "payee": set()}


def test_a_boot_makes_the_tables_that_are_missing_and_leaves_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A database stamped as migrated may lack a table no migration made."""
    engine = create_engine("sqlite://")
    _expected().tables["ledger"].create(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO ledger VALUES (1, 'kept')")
    monkeypatch.setattr(SQLModel, "metadata", _expected())
    monkeypatch.setattr("app.core.db.engine", engine)

    _create_missing_tables()

    assert schema_gaps(engine, _expected()) == {}
    with engine.begin() as conn:
        kept = conn.exec_driver_sql("SELECT key FROM ledger").scalars().all()
    assert kept == ["kept"]


@pytest.mark.parametrize(
    ("signature", "ran"),
    [
        (("row", "ledger", "id = 1"), True),
        (("row", "main.ledger", "id = 1"), True),
        (("row", "ledger", "id = 2"), False),
        (("row", "nothing", "id = 1"), False),  # no such table yet
        (("unheard-of", "ledger"), False),
    ],
)
def test_a_migration_that_only_adds_a_row_ran_if_the_row_is_there(
    signature: tuple[str, ...], ran: bool
) -> None:
    engine = create_engine("sqlite://")
    _expected().tables["ledger"].create(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO ledger VALUES (1, 'kept')")
        facts = _SchemaFacts(tables=set(), columns={}, foreign_keys={})

        assert _signature_satisfied(signature, facts, conn) is ran
