"""Which revisions a project needs, and which it has."""

from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

from aegis.core import migration_generator
from aegis.core.component_files import get_template_path
from aegis.core.components import COMPONENTS
from aegis.core.migration_generator import (
    MIGRATION_SPECS,
    get_existing_migrations,
    get_next_revision_id,
    get_previous_revision,
    get_services_needing_migrations,
    service_has_migration,
)
from aegis.core.migration_spec import collect_migrations
from aegis.core.render_diff import build_template_env
from aegis.core.services import SERVICES
from tests.core._compose import render
from tests.core._data_after import run_data_after

AUTH = {"include_auth": True}
BLOG = {"include_blog": True}
FINANCE = {"include_finance": True}
PAYMENT = {"include_payment": True}
SCHEDULER = {"include_scheduler": True}
AI = {"include_ai": True, "ai_backend": "sqlite"}
AI_EXTRAS = {"ai_rag": True, "ai_voice": True, "ai_evals": True}

AUTH_TABLES = ["auth", "auth_tokens"]
AI_ROWS = ["ai_one_shape_prompts", "ai_asks_prompts", "ai_unasked_prompts"]
VOICE_ROWS = [*AI_ROWS, "ai_voice_writes_currency"]


NEEDED: list[tuple[dict[str, Any], list[str]]] = [
    ({}, []),
    (AUTH, AUTH_TABLES),
    # Organizations need roles: the level brings both, a flag its own.
    (AUTH | {"auth_level": "basic"}, AUTH_TABLES),
    (AUTH | {"auth_level": "rbac"}, [*AUTH_TABLES, "auth_rbac"]),
    (AUTH | {"auth_level": "org"}, [*AUTH_TABLES, "auth_rbac", "auth_org"]),
    (AUTH | {"include_auth_rbac": "yes"}, [*AUTH_TABLES, "auth_rbac"]),
    (AUTH | {"include_auth_org": "yes"}, [*AUTH_TABLES, "auth_org"]),
    (AUTH | {"include_auth_org": "no"}, AUTH_TABLES),
    ({"include_auth": False, "include_auth_org": "yes"}, []),
    # AI keeps rows only on a database, whatever else is on.
    (AI, ["ai", "ai_agents", "ai_sentiment", *AI_ROWS, "change_queue"]),
    (
        AI | {"ai_rag": True},
        [
            "ai",
            "ai_agents",
            "ai_knowledge",
            "ai_sentiment",
            *AI_ROWS,
            "change_queue",
        ],
    ),
    (
        AI | {"ai_voice": True, "ai_rag": False, "ai_evals": False},
        [
            "ai",
            "ai_agents",
            "ai_sentiment",
            "ai_voice",
            *VOICE_ROWS,
            "change_queue",
        ],
    ),
    (
        AI | {"ai_backend": "postgres", "ai_evals": True},
        ["ai", "ai_agents", "ai_sentiment", "ai_evals", *AI_ROWS, "change_queue"],
    ),
    (AI | AI_EXTRAS | {"ai_backend": "memory"}, []),
    (AI | AI_EXTRAS | {"include_ai": False}, []),
    (
        AUTH | AI | AI_EXTRAS,
        [
            *AUTH_TABLES,
            "ai",
            "ai_agents",
            "ai_knowledge",
            "ai_sentiment",
            "ai_voice",
            "ai_evals",
            *VOICE_ROWS,
            "change_queue",
        ],
    ),
    (BLOG, ["blog"]),
    ({"include_documents": True}, ["documents"]),
    (FINANCE, ["finance", "change_queue"]),
    # The key to the user follows both tables.
    (
        AUTH | FINANCE,
        [*AUTH_TABLES, "finance", "finance_auth_link", "change_queue"],
    ),
    ({"include_tracker": True}, ["tracker", "change_queue"]),
    ({"include_research": True}, ["research"]),
    ({"include_meetings": True}, ["meetings"]),
    ({"include_insights": True}, ["insights"]),
    (PAYMENT, ["payment", "payment_every_plan"]),
    (
        AUTH | PAYMENT,
        [*AUTH_TABLES, "payment", "payment_auth_link", "payment_every_plan"],
    ),
    (SCHEDULER | {"scheduler_backend": "postgres"}, ["scheduler"]),
    (SCHEDULER | {"scheduler_backend": "sqlite"}, ["scheduler"]),
    (SCHEDULER | {"scheduler_backend": "memory"}, []),
]


@pytest.mark.parametrize(("answers", "needed"), NEEDED)
def test_the_revisions_a_stack_needs(
    answers: dict[str, Any], needed: list[str]
) -> None:
    assert get_services_needing_migrations(answers) == needed
    # Copier's other way to say it.
    said = {k: {True: "yes", False: "no"}.get(v, v) for k, v in answers.items()}
    assert get_services_needing_migrations(said) == needed
    assert set(needed) <= set(MIGRATION_SPECS)


def test_every_services_revision_is_asked_for_by_some_stack() -> None:
    """One that none asks for has a table no project ever gets."""
    services = collect_migrations(SERVICES.values())
    assert set(services) <= {name for _, needed in NEEDED for name in needed}


def test_two_parts_that_ship_one_revision_ship_the_same() -> None:
    """The queue comes with whatever can propose; the last one's is used."""
    parts = [*SERVICES.values(), *COMPONENTS.values()]
    shipped = [migration for part in parts for migration in part.migrations]
    assert all(MIGRATION_SPECS[each.service_name] is each for each in shipped)


def test_the_schedulers_tables_have_their_own_schema() -> None:
    assert MIGRATION_SPECS["scheduler"].schema == "scheduler"


@pytest.mark.parametrize(
    ("part", "model"),
    [("deploy", "models"), ("mcp", "models/calls"), ("secrets", "models")],
)
def test_so_do_a_components(part: str, model: str) -> None:
    """Apart from the services' tables. SQLite has none to put them in."""
    assert MIGRATION_SPECS[part].schema == part
    named = f'"schema": "{part}"'
    name = f"app/components/{part}/{model}.py.jinja"
    text = render(name, database_engine="postgres")
    assert text.count(named) == text.count("table=True") > 0
    assert named not in render(name, database_engine="sqlite")


def test_a_customer_can_have_a_second_plan_once_it_has_run(conn: sa.Connection) -> None:
    """The index that refused one is gone, and a project made without it
    runs the same revision. Undone, there is one for the revision that made
    it to drop, and it refuses nobody."""
    conn.exec_driver_sql("CREATE TABLE payment_subscription (customer_id INTEGER)")
    conn.exec_driver_sql(
        "CREATE UNIQUE INDEX uq_payment_subscription_active_per_customer "
        "ON payment_subscription (customer_id)"
    )
    spec = MIGRATION_SPECS["payment_every_plan"]
    up, down = map(migration_generator._data_lines, (spec.data_sql, spec.undo_sql))

    for _ in range(2):
        run_data_after(conn, up)

    conn.exec_driver_sql("INSERT INTO payment_subscription VALUES (1), (1)")
    run_data_after(conn, down)
    conn.exec_driver_sql("DROP INDEX uq_payment_subscription_active_per_customer")


def _project(root: Path, revisions: list[str] | None) -> Path:
    """A project with these revision files; None has no folder for them."""
    if revisions is not None:
        versions = root / "alembic" / "versions"
        versions.mkdir(parents=True)
        for name in revisions:
            (versions / name).touch()
    return root


@pytest.mark.parametrize(
    ("files", "ids", "previous", "following"),
    [
        (None, [], None, "001"),
        ([], [], None, "001"),
        (["001_auth.py", "002_ai.py", "__init__.py"], ["001", "002"], "002", "003"),
        (
            ["003_third.py", "001_first.py", "002_second.py"],
            ["001", "002", "003"],
            "003",
            "004",
        ),
    ],
)
def test_the_revisions_a_project_has(
    files: list[str] | None,
    ids: list[str],
    previous: str | None,
    following: str,
    tmp_path: Path,
) -> None:
    project = _project(tmp_path, files)

    assert get_existing_migrations(project) == ids
    assert get_previous_revision(project) == previous
    assert get_next_revision_id(project) == following


@pytest.mark.parametrize(
    ("files", "service", "has"),
    [
        (None, "auth", False),
        (["001_auth.py"], "auth", True),
        (["001_auth.py"], "ai", False),
    ],
)
def test_whether_a_service_has_its_revision(
    files: list[str] | None, service: str, has: bool, tmp_path: Path
) -> None:
    assert service_has_migration(_project(tmp_path, files), service) is has


def test_the_alembic_bootstrap_formats_what_it_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An add that brings the first migrations writes ``alembic/env.py``
    after the add's own format pass, so the bootstrap formats it, as the
    generator does its revisions; else ``make check`` fails on a file the
    user never touched (aegis-stack#1424)."""
    formatted: list[str] = []
    monkeypatch.setattr(
        migration_generator,
        "ruff_fix_files",
        lambda project, paths: formatted.extend(paths) or True,
    )
    monkeypatch.setattr(migration_generator, "_pin_alembic", lambda project: None)
    answers = {"project_slug": "demo", "database_engine": "sqlite"}

    migration_generator.bootstrap_alembic(
        tmp_path, build_template_env(get_template_path()), answers
    )

    assert str(tmp_path / "alembic" / "env.py") in formatted


def test_migration_tool_files_match_template_cli_tools() -> None:
    """Every ``app/cli/migrate_*.py.jinja`` tool is listed in
    ``MIGRATION_TOOL_FILES`` and bootstrapped with ``alembic/`` (#1448)."""
    cli_dir = get_template_path() / "{{ project_slug }}" / "app" / "cli"
    templated = sorted(
        f"app/cli/{p.name.removesuffix('.jinja')}"
        for p in cli_dir.glob("migrate_*.py.jinja")
    )
    assert len(templated) == 8
    assert templated == migration_generator.MIGRATION_TOOL_FILES
    assert set(templated) <= set(migration_generator.ALEMBIC_TEMPLATE_FILES)
