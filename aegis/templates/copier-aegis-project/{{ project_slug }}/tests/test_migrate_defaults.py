"""Boolean server defaults render the same on SQLite and PostgreSQL.

A revision written against scratch SQLite compiled a model's ``false()`` to
``sa.text('0')``, and a reflected table's default is the text ``'0'``:
PostgreSQL rejects both for a boolean column.
"""

from typing import Any

import pytest

# A stack without a database has neither alembic nor SQLAlchemy.
pytest.importorskip("alembic", reason="no database component in this stack")

import sqlalchemy as sa  # noqa: E402

from app.cli.migrate_defaults import render_item  # noqa: E402


class _Context:
    def __init__(self) -> None:
        self.imports: set[str] = set()


def _rendered(column_type: Any, default: Any, context: Any = None) -> Any:
    column = sa.Column("c", column_type, server_default=default)
    return render_item("server_default", column.server_default, context or _Context())


@pytest.mark.parametrize(
    ("default", "word"),
    [
        (sa.false(), "sa.false()"),
        (sa.true(), "sa.true()"),
        (sa.text("'0'"), "sa.false()"),  # as SQLite reflects it
        (sa.text("1"), "sa.true()"),
    ],
)
def test_a_boolean_default_renders_dialect_neutral(default: Any, word: str) -> None:
    context = _Context()

    assert _rendered(sa.Boolean(), default, context) == word
    assert "import sqlalchemy as sa" in context.imports


def test_other_defaults_are_left_to_alembic() -> None:
    assert _rendered(sa.Integer(), sa.text("0")) is False
    assert _rendered(sa.Boolean(), sa.text("'x'")) is False
