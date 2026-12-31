"""``make migrate-fix`` on a database older than the models: what is missing
is written as a revision and applied, in whichever schema it belongs."""

from collections.abc import Callable
from pathlib import Path
import shutil
import sys

import pytest

pytest.importorskip("alembic", reason="no database component in this stack")

import sqlalchemy as sa  # noqa: E402
from sqlmodel import AutoString, SQLModel  # noqa: E402

from app.cli import migrate_fix  # noqa: E402
from app.cli.migrate_gen import _connection  # noqa: E402

ALEMBIC = Path(__file__).parents[1] / "alembic"
BASE = "revision = '001'\ndown_revision = None\n\n\ndef upgrade() -> None:\n    pass\n"

Models = Callable[[sa.MetaData, str | None], None]


def _old(metadata: sa.MetaData, schema: str | None) -> None:
    sa.Table(
        "account",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        schema=schema,
    )


def _new(metadata: sa.MetaData, schema: str | None) -> None:
    prefix = f"{schema}." if schema else ""
    sa.Table(
        "account",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("name", AutoString, nullable=False),
        sa.Column("is_open", sa.Boolean, nullable=False, default=True),
        sa.Column("balance", sa.Numeric(12, 2)),
        schema=schema,
    )
    sa.Table(
        "entry",
        metadata,
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "account_id",
            sa.ForeignKey(f"{prefix}account.id"),
            nullable=False,
            index=True,
        ),
        schema=schema,
    )


@pytest.fixture(params=[None, "books"], ids=["no schema", "in a schema"])
def old_database(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[sa.Engine, str | None]:
    """The project's alembic, on a database with ``_old``'s table, one row
    in it, and a table of somebody else's; the models are ``_new``'s."""
    schema: str | None = request.param
    shutil.copytree(
        ALEMBIC, tmp_path / "alembic", ignore=shutil.ignore_patterns("versions", "__*")
    )
    versions = tmp_path / "alembic" / "versions"
    versions.mkdir()
    (versions / "001_base.py").write_text(BASE)
    old, new = sa.MetaData(), sa.MetaData()
    _old(old, schema)
    _new(new, schema)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(SQLModel, "metadata", new)
    with _connection(None, tmp_path) as conn:
        old.create_all(conn)
        conn.execute(old.sorted_tables[0].insert().values(id=1))
        conn.exec_driver_sql("CREATE TABLE theirs (id INTEGER)")
        conn.commit()
        engine = conn.engine
    monkeypatch.setattr(migrate_fix, "engine", engine)
    monkeypatch.setattr(sa, "engine_from_config", lambda *_args, **_kwargs: engine)
    monkeypatch.setattr(migrate_fix, "_apply_now", lambda: True)
    return engine, schema


def test_a_scratch_database_is_closed_when_done_with() -> None:
    """Windows will not delete a file that is open: the scratch folder could
    not be removed, and a new project's revisions were never applied."""
    with _connection(None, None) as conn:
        held, error = conn.connection.driver_connection, conn.dialect.loaded_dbapi.Error
    with pytest.raises(error):
        held.cursor().execute("SELECT 1")


def test_what_is_missing_is_added_and_nothing_is_left(
    old_database: tuple[sa.Engine, str | None], capsys: pytest.CaptureFixture[str]
) -> None:
    engine, schema = old_database

    migrate_fix.main()

    said = capsys.readouterr().out
    prefix = f"{schema}." if schema else ""
    assert f"{prefix}account.name" in said
    assert f"{prefix}entry" in said
    with engine.connect() as conn:
        account, entry = (
            sa.Table(name, sa.MetaData(), autoload_with=conn, schema=schema)
            for name in ("account", "entry")
        )
        rows = [tuple(row) for row in conn.execute(sa.select(account))]
        assert "theirs" in sa.inspect(conn).get_table_names()
    # The row that was there gets the model's default, else its type's zero.
    assert rows == [(1, "", True, None)]
    assert str(account.c.balance.type) == "NUMERIC(12, 2)"
    assert [fk.target_fullname for fk in entry.c.account_id.foreign_keys] == [
        f"{prefix}account.id"
    ]
    assert [[c.name for c in ix.columns] for ix in entry.indexes] == [["account_id"]]

    with pytest.raises(SystemExit) as done:
        migrate_fix.main()

    assert done.value.code == 0
    assert len(list(Path("alembic/versions").glob("*.py"))) == 2


def test_a_fix_can_be_taken_back(old_database: tuple[sa.Engine, str | None]) -> None:
    engine, schema = old_database
    migrate_fix.main()

    migrate_fix.command.downgrade(migrate_fix.Config("alembic/alembic.ini"), "001")

    with engine.connect() as conn:
        found = sa.inspect(conn)
        assert not found.has_table("entry", schema=schema)
        assert [c["name"] for c in found.get_columns("account", schema=schema)] == [
            "id"
        ]
