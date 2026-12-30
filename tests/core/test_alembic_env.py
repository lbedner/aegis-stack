"""What ``alembic/env.py`` does for every revision that runs through it.

Revisions written under sqlmodel 0.0.45+ must still load below it.

sqlmodel 0.0.45 added ``UTCDateTime`` and autogenerate names it in every
revision it renders for a ``datetime`` column. The template then pinned
sqlmodel below 0.0.45 (0.0.45 rejects the naive UTC timestamps the template
writes), so a project generated in that window updates onto a sqlmodel that
no longer has the type its own revisions call, and every migration fails.
``env.py`` runs before any revision, so it keeps the name resolvable.
"""

from __future__ import annotations

import sys
from contextlib import nullcontext
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import alembic
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext

from tests.core._compose import render
from tests.core._data_after import rows, stub_module


def _env_py(**answers: object) -> str:
    return render("alembic/env.py.jinja", include_database=True, **answers)


def _stub_app(
    monkeypatch: pytest.MonkeyPatch, sqltypes: ModuleType, url: str = "sqlite://"
) -> None:
    """The project env.py imports, its database at ``url``."""
    sql = stub_module("sqlmodel.sql", sqltypes=sqltypes)
    stubs = {
        "sqlmodel": stub_module(
            "sqlmodel", SQLModel=SimpleNamespace(metadata=None), sql=sql
        ),
        "sqlmodel.sql": sql,
        "sqlmodel.sql.sqltypes": sqltypes,
        "app": stub_module("app"),
        "app.core": stub_module("app.core"),
        "app.core.config": stub_module(
            "app.core.config",
            settings=SimpleNamespace(
                DATABASE_URL=url, database_url_effective=url, migration_database_url=url
            ),
        ),
        "app.core.model_registry": stub_module(
            "app.core.model_registry", import_all_models=lambda: None
        ),
    }
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)


def _load_env(monkeypatch: pytest.MonkeyPatch, sqltypes: ModuleType) -> None:
    """Execute env.py against stubs for everything but the sqltypes module."""
    _stub_app(monkeypatch, sqltypes)
    monkeypatch.setattr(alembic, "context", MagicMock(), raising=False)
    exec(compile(_env_py(), "env.py", "exec"), {"__file__": "/demo/alembic/env.py"})  # noqa: S102


def test_a_revision_naming_utc_datetime_loads_below_0_0_45(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sqltypes = stub_module("sqlmodel.sql.sqltypes")
    _load_env(monkeypatch, sqltypes)

    column_type = sqltypes.UTCDateTime()

    assert isinstance(column_type, sa.DateTime)
    assert column_type.timezone is True


def test_a_real_utc_datetime_is_left_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    real = object()
    sqltypes = stub_module("sqlmodel.sql.sqltypes", UTCDateTime=real)
    _load_env(monkeypatch, sqltypes)

    assert sqltypes.UTCDateTime is real


def _config(
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    url: str = "sqlite://",
    **answers: object,
) -> Config:
    """The project at ``root``, with its ``env.py`` and no revision yet."""
    _stub_app(monkeypatch, stub_module("sqlmodel.sql.sqltypes"), url)
    monkeypatch.setattr(sys, "path", list(sys.path))
    (root / "versions").mkdir()
    (root / "env.py").write_text(_env_py(**answers))
    config = Config()
    config.set_main_option("script_location", str(root))
    return config


@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
@pytest.mark.parametrize(
    "answers",
    [
        {"database_engine": "sqlite"},
        {"database_engine": "postgres", "postgres_provider": "docker"},
        {"database_engine": "postgres", "postgres_provider": "neon"},
    ],
    ids=["sqlite", "postgres", "neon"],
)
def test_a_percent_encoded_password_reaches_the_engine_as_it_was_set(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    answers: dict[str, str],
    offline: bool,
) -> None:
    """Alembic's config reads ``%`` as interpolation, so ``%40`` raised
    before any migration ran."""
    url = "postgresql://app:p%40x@db/app"
    connected: list[str] = []

    def engine_from_config(section: dict[str, str], **_: Any) -> sa.Engine:
        connected.append(section["sqlalchemy.url"])
        return sa.create_engine("sqlite://")

    config = _config(monkeypatch, tmp_path, url, **answers)
    monkeypatch.setattr(sa, "engine_from_config", engine_from_config)

    command.upgrade(config, "head", sql=offline)

    assert config.get_main_option("sqlalchemy.url") == url
    assert connected == ([] if offline else [url])


def test_a_callers_option_wins_over_every_one_env_sets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``migrate_gen`` hands its own options in. One that ``env.py`` also
    gave as a keyword raised ``configure() got multiple values``."""
    given: list[dict[str, Any]] = []

    def configure(_: EnvironmentContext, connection: Any = None, **said: Any) -> None:
        given.append(said)

    config = _config(monkeypatch, tmp_path)
    monkeypatch.setattr(EnvironmentContext, "configure", configure)
    monkeypatch.setattr(EnvironmentContext, "run_migrations", lambda _: None)
    monkeypatch.setattr(
        EnvironmentContext, "begin_transaction", lambda _: nullcontext()
    )
    config.attributes["connection"] = object()

    command.upgrade(config, "head")
    mine = dict.fromkeys(given[0], "mine") | {"compare_type": "mine"}
    config.attributes["configure"] = mine
    command.upgrade(config, "head")

    assert "include_schemas" in given[0]
    assert given[1] == mine


def test_a_failed_revision_leaves_the_ones_before_it_done(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Every revision ran in one transaction, so a late failure took back the
    earlier ones: no ``alembic_version`` row and no tables, which surfaced
    as missing tables at runtime, nowhere near the migration that failed."""
    config = _config(monkeypatch, tmp_path)
    for revision, before, does in (("001", None, "pass"), ("002", "001", "1 / 0")):
        (tmp_path / "versions" / f"{revision}.py").write_text(
            f"revision = {revision!r}\ndown_revision = {before!r}\n\n\n"
            f"def upgrade() -> None:\n    {does}\n"
        )
    # As on Postgres, whose DDL a transaction holds.
    config.attributes["configure"] = {"transactional_ddl": True}

    with sa.create_engine("sqlite://").connect() as connection:
        config.attributes["connection"] = connection
        with pytest.raises(ZeroDivisionError):
            command.upgrade(config, "head")
        connection.rollback()
        assert rows(connection, "SELECT version_num FROM alembic_version") == [("001",)]
