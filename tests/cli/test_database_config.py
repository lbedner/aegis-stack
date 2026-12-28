"""What a generated project's settings, ``db.py``, compose and env files hold
for each database: none, SQLite, Postgres, and Neon."""

import ast
import ssl
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from aegis.core.template_generator import TemplateGenerator
from tests.cli.test_utils import (
    assert_database_config_absent,
    assert_db_file_structure,
)
from tests.core._compose import load

if TYPE_CHECKING:
    from tests.cli.conftest import ProjectFactory


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text())


def _settings(config: ast.Module) -> dict[str, str]:
    """Each setting that has a default, and that default as it is written."""
    return {
        ast.unparse(node.target): ast.unparse(node.value)
        for node in ast.walk(config)
        if isinstance(node, ast.AnnAssign) and node.value
    }


def _env(path: Path) -> dict[str, str]:
    lines = path.read_text().splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line)


@pytest.mark.parametrize(
    ("components", "included"), [(["database"], "yes"), ([], "no")]
)
def test_the_answer_follows_the_component(components: list[str], included: str) -> None:
    context = TemplateGenerator("demo", components).get_template_context()
    assert context["include_database"] == included


def test_no_database(project_factory: "ProjectFactory") -> None:
    core = project_factory("base") / "app/core"
    assert_database_config_absent((core / "config.py").read_text())
    assert not (core / "db.py").exists()


def test_sqlite(project_factory: "ProjectFactory") -> None:
    core = project_factory("base_with_database") / "app/core"
    config = _parse(core / "config.py")
    settings = _settings(config)
    assert settings["DATABASE_URL"] == "'sqlite:///./data/app.db'"
    assert settings["DATABASE_ENGINE_ECHO"] == "False"
    assert settings["DATABASE_CONNECT_ARGS"] == "{'check_same_thread': False}"
    # What the connect args are typed with.
    typing = [n for n in config.body if getattr(n, "module", "") == "typing"]
    assert "Any" in {alias.name for n in typing for alias in n.names}  # type: ignore[attr-defined]
    assert_db_file_structure((core / "db.py").read_text())


def test_postgres(project_factory: "ProjectFactory") -> None:
    project = project_factory("base_with_database_postgres")
    url = f"postgresql://postgres:postgres@postgres:5432/{project.name}"
    config = project / "app/core/config.py"
    assert _settings(_parse(config))["DATABASE_URL"] == repr(url)
    assert _env(project / ".env.example")["DATABASE_URL"] == url
    for only_sqlite in ("sqlite:///", "DATABASE_CONNECT_ARGS"):
        assert only_sqlite not in config.read_text()

    # The URL converter is the one place that may name the aiosqlite driver:
    # every project's tests run on SQLite.
    db = (project / "app/core/db.py").read_text()
    assert "postgresql+asyncpg://" in db
    for only_sqlite in (
        "PRAGMA foreign_keys",
        "DATABASE_PATH",
        "apply_sqlite_pragmas",
        "NullPool",
    ):
        assert only_sqlite not in db

    compose = load((project / "docker-compose.yml").read_text())
    service = compose["services"]["postgres"]
    assert service["image"] == "postgres:16-alpine"
    assert service["volumes"] == ["postgres-data:/var/lib/postgresql/data"]
    assert "pg_isready" in service["healthcheck"]["test"][1]
    assert "postgres-data" in compose["volumes"]


def test_neon(project_factory: "ProjectFactory") -> None:
    """Dev runs the same local container as Postgres; production is the cloud,
    with no container. One codebase works in both, by the URL it is given.
    With auth, as a bare database stack never has an ``alembic/`` tree."""
    project = project_factory("neon_full")

    # Its pooler hands a connection to anyone, so the driver may keep no
    # prepared statements.
    db = _parse(project / "app/core/db.py")
    neon = [n for n in db.body if isinstance(n, ast.FunctionDef) and "neon" in n.name]
    scope: dict[str, Any] = {"ssl": ssl, "uuid": uuid, "Any": Any}
    exec(compile(ast.Module(neon, []), "db.py", "exec"), scope)
    connect_args = scope["_neon_async_connect_args"]
    pooled = connect_args("postgresql://u:p@ep-x-pooler.eu.aws.neon.tech/db")
    assert pooled["statement_cache_size"] == 0
    assert connect_args("postgresql://postgres:postgres@postgres:5432/db") == {}

    # Migrations go to the direct URL, not to the pooler.
    config = _parse(project / "app/core/config.py")
    assert _settings(config)["DATABASE_URL_UNPOOLED"] == "None"
    names = {n.name for n in ast.walk(config) if isinstance(n, ast.FunctionDef)}
    assert "migration_database_url" in names
    migrated = 'set_main_option("sqlalchemy.url", settings.migration_database_url)'
    assert migrated in (project / "alembic/env.py").read_text()

    deploy = _env(project / ".env.deploy.example")
    assert "-pooler." in deploy["DATABASE_URL"]
    assert "-pooler." not in deploy["DATABASE_URL_UNPOOLED"]
    for url in (deploy["DATABASE_URL"], deploy["DATABASE_URL_UNPOOLED"]):
        assert ".neon.tech/" in url

    production = load((project / "docker-compose.prod.yml").read_text())
    assert "postgres" not in production["services"]
