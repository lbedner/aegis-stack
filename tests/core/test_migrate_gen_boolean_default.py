"""Boolean server_default rendering stays dialect-neutral on SQLite fallback (#2386)."""

from __future__ import annotations

from typing import Any, Literal

import sqlalchemy as sa
from alembic.operations import ops
from jinja2 import Environment, FileSystemLoader

from aegis.core.component_files import get_copier_defaults, get_template_path

PROJECT_SLUG_PLACEHOLDER = "{{ project_slug }}"


def _boolean_default_helpers() -> dict[str, Any]:
    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    source = env.get_template(
        f"{PROJECT_SLUG_PLACEHOLDER}/app/cli/migrate_gen.py.jinja"
    ).render({**get_copier_defaults(), "include_database": True})
    start = source.index("def _normalize_boolean_defaults(")
    end = source.index("def generate(")
    namespace: dict[str, Any] = {
        "Any": Any,
        "Literal": Literal,
        "Boolean": sa.Boolean,
        "DefaultClause": sa.DefaultClause,
        "False_": sa.sql.elements.False_,
        "True_": sa.sql.elements.True_,
        "TextClause": sa.TextClause,
        "false": sa.false,
        "true": sa.true,
        "ops": ops,
    }
    exec(source[start:end], namespace)  # noqa: S102
    return namespace


class _FakeAutogenContext:
    def __init__(self) -> None:
        self.imports: set[str] = set()


def test_boolean_server_defaults_render_dialect_neutral() -> None:
    ns = _boolean_default_helpers()
    render_item = ns["_render_item"]
    normalize = ns["_normalize_boolean_defaults"]

    ctx = _FakeAutogenContext()
    assert render_item("server_default", sa.DefaultClause(sa.false()), ctx) == "sa.false()"
    assert render_item("server_default", sa.DefaultClause(sa.true()), ctx) == "sa.true()"
    assert "import sqlalchemy as sa" in ctx.imports

    col = sa.Column("per_subject", sa.Boolean(), server_default=sa.text("0"), nullable=False)
    create_op = ops.CreateTableOp("context_module", [col])
    normalize([create_op])
    assert render_item("server_default", col.server_default, ctx) == "sa.false()"
