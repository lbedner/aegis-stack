"""A column added to a table that already has rows needs a value for them.

The generator derives revisions by diffing the models against a scratch
database that is empty by construction, and every database the revision
then runs on is not. These are the fast checks for that gap; the end-to-end
proof is the published-release pair in the upgrade matrix, which is slow
and needs the network, so it never runs on a pull request.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic.operations import ops
from jinja2 import Environment, FileSystemLoader

from aegis.core.component_files import get_copier_defaults, get_template_path
from aegis.core.migration_generator import _prepend_to_upgrade

PROJECT_SLUG_PLACEHOLDER = "{{ project_slug }}"


def _render(module: str) -> str:
    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    return env.get_template(
        f"{PROJECT_SLUG_PLACEHOLDER}/app/cli/{module}.py.jinja"
    ).render({**get_copier_defaults(), "include_database": True})


def _generator_module() -> Any:
    """The project's ``migrate_backfill`` and ``migrate_gen._additive``,
    rendered and executed in isolation.

    Rendered rather than imported: the files ship as templates, and the
    logic under test only exists once Jinja has run. Both import the
    project (its models, its registry), which does not exist here, so only
    the pure functions are taken: everything under test operates on
    alembic ops and needs no project.
    """
    backfill = _render("migrate_backfill")
    namespace: dict[str, Any] = {
        "Any": Any,
        "text": sa.text,
        "os": __import__("os"),
        "ops": ops,
        # No project models here, so a JSON field's factory is never found.
        "SQLModel": SimpleNamespace(_sa_registry=SimpleNamespace(mappers=[])),
    }
    exec(backfill[backfill.index("def _env_set(") :], namespace)  # noqa: S102
    exec(_additive_source(_render("migrate_gen")), namespace)  # noqa: S102
    return namespace


def _additive_source(source: str) -> str:
    start = source.index("def _additive(")
    end = source.index("def _qualified(")
    return source[start:end]


def _add_column(
    column: sa.Column[Any], table: str = "llm_deployment"
) -> ops.AddColumnOp:
    return ops.AddColumnOp(table, column)


class TestBackfillingAnAddedColumn:
    """``backfill_not_null``: what the rows that predate the column get."""

    def test_the_models_default_becomes_a_server_default(self) -> None:
        gen = _generator_module()
        column = sa.Column("enabled", sa.Boolean(), nullable=False, default=True)

        gen["backfill_not_null"](_add_column(column))

        # Without this the column arrives NOT NULL with nothing to fill it:
        # SQLModel's default is Python-side and the database never sees it.
        assert column.server_default is not None

    def test_the_column_survives_the_copy_alembic_makes(self) -> None:
        """Autogenerate copies every column it renders. A bare ``text()``
        assigned to ``server_default`` is not a ``DefaultClause`` and the
        copy dies on it (``'TextClause' object has no attribute '_copy'``),
        which is how adding ``large_language_model.mode`` broke."""
        gen = _generator_module()
        column = sa.Column("mode", sa.String(32), nullable=False, default="chat")

        gen["backfill_not_null"](_add_column(column))

        default = column._copy().server_default
        assert isinstance(default, sa.DefaultClause)
        assert str(default.arg) == "'chat'"

    def test_a_boolean_default_is_a_boolean_literal(self) -> None:
        """Postgres refuses ``DEFAULT 1`` on a boolean column ("default
        expression is of type integer"); ``true`` reads on both engines."""
        gen = _generator_module()
        column = sa.Column("enabled", sa.Boolean(), nullable=False, default=True)

        gen["backfill_not_null"](_add_column(column))

        assert isinstance(column.server_default, sa.DefaultClause)
        assert str(column.server_default.arg) == "true"

    def test_a_string_default_is_quoted_and_escaped(self) -> None:
        gen = _generator_module()
        column = sa.Column("label", sa.String(), nullable=False, default="it's")

        gen["backfill_not_null"](_add_column(column))

        assert isinstance(column.server_default, sa.DefaultClause)
        assert str(column.server_default.arg) == "'it''s'"

    def test_a_nullable_column_is_left_alone(self) -> None:
        gen = _generator_module()
        column = sa.Column("note", sa.String(), nullable=True)

        gen["backfill_not_null"](_add_column(column))

        assert column.server_default is None

    def test_a_required_column_with_no_default_is_refused_by_name(self) -> None:
        """A foreign key has no value the models can supply. Stopping here
        beats inventing one and failing inside alembic on someone's data."""
        gen = _generator_module()
        column = sa.Column("org_id", sa.Integer(), nullable=False)

        with pytest.raises(SystemExit) as caught:
            gen["backfill_not_null"](_add_column(column))

        assert "llm_deployment.org_id" in str(caught.value)

    def test_a_cleared_table_takes_the_column_anyway(self) -> None:
        """The caller empties it first, so there are no rows to fail on."""
        gen = _generator_module()
        gen["CLEARED_TABLES"].add("llm_deployment")
        column = sa.Column("org_id", sa.Integer(), nullable=False)

        gen["backfill_not_null"](_add_column(column))

        assert column.server_default is None


class TestFillingARequiredColumn:
    """A service whose ``data_after`` fills the column (#2329): added
    nullable, filled, then made required, rather than refused or given a
    default the model only needs for the migration's sake."""

    def test_it_goes_in_nullable_and_is_recorded_to_tighten(self) -> None:
        gen = _generator_module()
        gen["FILLING"] = True
        column = sa.Column("voice", sa.String(), nullable=False)
        op = _add_column(column, "voice_profile")

        gen["backfill_not_null"](op)

        assert op.column.nullable is True
        assert column.nullable is False  # the model's own column is untouched
        assert gen["FILLED"] == [("voice_profile", None, "voice")]

    def test_without_a_fill_it_is_still_refused(self) -> None:
        gen = _generator_module()
        column = sa.Column("voice", sa.String(), nullable=False)

        with pytest.raises(SystemExit):
            gen["backfill_not_null"](_add_column(column, "voice_profile"))


class TestClearingATableFirst:
    """``cleared_tables``: the DELETE that runs before the revision's DDL."""

    REVISION = 'def upgrade() -> None:\n    op.create_table("llm_deployment")\n'

    def test_the_clear_lands_above_the_ddl(self) -> None:
        out = _prepend_to_upgrade("004_ai.py", self.REVISION, ["llm_deployment"])

        assert out.index("DELETE FROM llm_deployment") < out.index("create_table")

    def test_the_clear_is_guarded_on_the_table_existing(self) -> None:
        """The same revision CREATES the table on a fresh project, where the
        clear would otherwise be the first statement to run and fail."""
        out = _prepend_to_upgrade("004_ai.py", self.REVISION, ["llm_deployment"])

        assert 'has_table("llm_deployment")' in out
