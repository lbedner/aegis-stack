"""A service's ``data_after`` body run as its revision runs it: the body of
an ``upgrade()`` with alembic's ``op`` and ``sa`` in scope, against ``conn``;
and the app modules it reaches for, stood in for (the framework's tests run
with no app)."""

import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

from aegis.core.migration_generator import _place_data_statements


def run_data_after(conn: sa.Connection, body: str) -> None:
    namespace: dict[str, object] = {
        "op": Operations(MigrationContext.configure(conn)),
        "sa": sa,
    }
    exec(compile(f"def upgrade():\n{body}\n", "revision", "exec"), namespace)
    namespace["upgrade"]()  # type: ignore[operator]


def rows(conn: sa.Connection, sql: str) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in conn.exec_driver_sql(sql).all()]


def columns(conn: sa.Connection, table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(conn).get_columns(table)}


def placed(root: Path, service: str, body: str, head: str = "", **specs: Any) -> str:
    """The ``upgrade()`` of ``service``'s revision, whose schema statements
    are ``body``, once its data statements are put in it."""
    revision = root / f"041_{service}.py"
    revision.write_text(
        f'"""{service}"""\n\nrevision = "041"\ndepends_on = None\n{head}\n\n'
        f"def upgrade() -> None:\n{body}\n\n\n"
        "def downgrade() -> None:\n    pass\n"
    )
    _place_data_statements(root, [service], [revision], specs or None)
    return revision.read_text().partition("def downgrade")[0]


def stub_module(
    name: str, monkeypatch: pytest.MonkeyPatch | None = None, /, **attrs: object
) -> ModuleType:
    """A module ``name`` holding ``attrs``; with ``monkeypatch``, also what
    importing ``name`` gives for the rest of the test."""
    module = ModuleType(name)
    module.__dict__.update(attrs)
    if monkeypatch is not None:
        monkeypatch.setitem(sys.modules, name, module)
    return module
