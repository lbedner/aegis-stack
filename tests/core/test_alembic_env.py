"""Revisions written under sqlmodel 0.0.45+ must still load below it.

sqlmodel 0.0.45 added ``UTCDateTime`` and autogenerate names it in every
revision it renders for a ``datetime`` column. The template then pinned
sqlmodel below 0.0.45 (0.0.45 rejects the naive UTC timestamps the template
writes), so a project generated in that window updates onto a sqlmodel that
no longer has the type its own revisions call, and every migration fails.
``env.py`` runs before any revision, so it keeps the name resolvable.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import alembic
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from jinja2 import Environment, FileSystemLoader

from aegis.core.component_files import get_copier_defaults, get_template_path
from tests.core._data_after import stub_module

PROJECT_SLUG_PLACEHOLDER = "{{ project_slug }}"


def _env_py(**answers: object) -> str:
    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    context = {
        **get_copier_defaults(),
        "project_slug": "demo",
        "include_database": True,
        **answers,
    }
    return env.get_template(f"{PROJECT_SLUG_PLACEHOLDER}/alembic/env.py.jinja").render(
        context
    )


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

    _stub_app(monkeypatch, stub_module("sqlmodel.sql.sqltypes"), url)
    monkeypatch.setattr(sa, "engine_from_config", engine_from_config)
    monkeypatch.setattr(sys, "path", list(sys.path))
    (tmp_path / "versions").mkdir()
    (tmp_path / "env.py").write_text(_env_py(**answers))
    config = Config()
    config.set_main_option("script_location", str(tmp_path))

    command.upgrade(config, "head", sql=offline)

    assert config.get_main_option("sqlalchemy.url") == url
    assert connected == ([] if offline else [url])
