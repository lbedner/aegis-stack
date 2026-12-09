"""A service's ``data_after`` body run as its revision runs it: the body of
an ``upgrade()`` with alembic's ``op`` and ``sa`` in scope, against ``conn``;
and the app modules it reaches for, stood in for (the framework's tests run
with no app)."""

import sys
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def run_data_after(conn: sa.Connection, body: str) -> None:
    namespace: dict[str, object] = {
        "op": Operations(MigrationContext.configure(conn)),
        "sa": sa,
    }
    exec(compile(f"def upgrade():\n{body}\n", "revision", "exec"), namespace)
    namespace["upgrade"]()  # type: ignore[operator]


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
