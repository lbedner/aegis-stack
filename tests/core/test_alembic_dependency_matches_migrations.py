"""A project has alembic exactly when something in it ships a migration.

``get_services_needing_migrations`` is the rule. Two templates keep a copy,
as they see the answers and nothing else: ``pyproject.toml``, for the
dependency, and the Postgres startup, for alembic in place of ``create_all``.
A part left off one had a migration and nothing to run it, or a table made
with no revision applied.
"""

from pathlib import Path
from typing import Any

import pytest

from aegis.commands import update
from aegis.constants import AnswerKeys
from aegis.core.components import COMPONENTS
from aegis.core.migration_generator import get_services_needing_migrations
from aegis.core.services import SERVICES
from tests.core._compose import render

DATABASE = {"include_database": True}
STACKS: dict[str, dict[str, Any]] = {
    "database": DATABASE,
    "deploy, no database": {"include_deploy": True},
    "scheduler in memory": {"include_scheduler": True},
    "scheduler on sqlite": {
        **DATABASE,
        "include_scheduler": True,
        "scheduler_backend": "sqlite",
    },
    "ai in memory": {"include_ai": True, "ai_backend": "memory"},
    "ai on sqlite": {**DATABASE, "include_ai": True, "ai_backend": "sqlite"},
    **{
        f"{name}, as it comes": {**DATABASE, AnswerKeys.include_key(name): True}
        for name, spec in {**SERVICES, **COMPONENTS}.items()
        if spec.migrations
    },
}


@pytest.mark.parametrize("stack", STACKS)
def test_each_copy_of_the_rule_agrees(stack: str) -> None:
    answers = STACKS[stack]
    migrates = bool(get_services_needing_migrations(answers))
    assert ('"alembic==' in render("pyproject.toml.jinja", **answers)) is migrates
    if "include_database" in answers:
        startup = render(
            "app/components/backend/startup/database_init.py.jinja",
            **{**answers, "database_engine": "postgres"},
        )
        assert ("def _check_and_stamp_existing_tables" in startup) is migrates


def test_an_update_writes_them_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It kept a list of its own, without the parts that are no service."""
    ran: dict[str, Any] = {}
    answers = {**DATABASE, "include_secrets": True}
    monkeypatch.setattr(
        update,
        "generate_missing_migrations",
        lambda _, given: ran.update(given=given) or [],
    )
    monkeypatch.setattr(
        update, "run_post_generation_tasks", lambda _, **said: ran.update(said) or True
    )

    update._run_postgen(tmp_path, answers)

    assert ran["given"] == answers
    assert ran["include_migrations"] is True


def test_database_without_migrations_drops_migration_tools_until_auth_added(
    make_project: Any,
    steps: Any,
    tmp_path: Path,
) -> None:
    """Init with only ``database`` removes all eight ``app/cli/migrate_*.py``
    tools alongside ``alembic/``; an unrelated ``aegis add`` does not recreate
    them; adding ``auth`` bootstraps ``alembic/``, all eight tools, and
    generates the initial revision (#1448)."""
    from aegis.core.manual_updater import ManualUpdater
    from aegis.core.migration_generator import MIGRATION_TOOL_FILES
    from tests.core.conftest import left_by_init

    kept = left_by_init(
        tmp_path / "init-db",
        ["alembic/env.py", *MIGRATION_TOOL_FILES, "app/core/db.py"],
        "database",
    )
    assert kept == {"app/core/db.py"}

    # Adding database and then an unrelated service without migrations never writes migrate_*.py
    project = make_project()
    res_db = ManualUpdater(project).add_component("database", run_post_gen=False)
    assert res_db.success, res_db.error_message
    assert not (project / "alembic").exists()
    assert not any((project / f).exists() for f in MIGRATION_TOOL_FILES)

    res_comms = ManualUpdater(project).add_service("comms", run_post_gen=False)
    assert res_comms.success, res_comms.error_message
    assert not (project / "alembic").exists()
    assert not any((project / f).exists() for f in MIGRATION_TOOL_FILES)

    # Adding auth bootstraps alembic/, all 8 tools, and generates the first revision
    steps.clear()
    res_auth = ManualUpdater(project).add_service("auth", run_post_gen=False)
    assert res_auth.success, res_auth.error_message
    assert (project / "alembic" / "env.py").is_file()
    assert all((project / f).is_file() for f in MIGRATION_TOOL_FILES)
    assert ("migrate_gen", "auth") in steps

    # Once alembic/ exists, render-diff still includes migration tools in shared scope
    assert set(MIGRATION_TOOL_FILES) <= set(ManualUpdater(project)._shared_scope)
    assert "SKIPPED" not in (
        Path(
            "aegis/templates/copier-aegis-project/{{ project_slug }}/tests/test_every_module_imports.py"
        ).read_text()
    )
