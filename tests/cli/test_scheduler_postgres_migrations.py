"""A scheduler that keeps its jobs in a database ships the migration for its
tables, and what running it takes. "Needs migrations" was once worked out from
the services alone, so a scheduler's project was missing each of these in turn.
"""

import re
from pathlib import Path

from .conftest import ProjectFactory
from .test_utils import run_aegis_command


def _scheduler_migration(project: Path) -> str:
    [migration] = (project / "alembic" / "versions").glob("*_scheduler.py")
    return migration.read_text()


def test_a_postgres_scheduler_can_run_its_migration(temp_output_dir: Path) -> None:
    where = ["--output-dir", str(temp_output_dir), "--no-interactive", "--yes"]
    result = run_aegis_command(
        "init", "schedpg", "--components", "scheduler[postgres]", *where
    )
    assert result.returncode == 0, f"init failed: {result.stderr}"

    project = temp_output_dir / "schedpg"
    answers = (project / ".copier-answers.yml").read_text().splitlines()
    assert "scheduler_backend: postgres" in answers
    # Without the package, ``from alembic import command`` finds the project's
    # own ``alembic/`` directory and the migration runner crashes.
    assert '"alembic==' in (project / "pyproject.toml").read_text()
    # Cleanup after generation removes ``alembic/`` where nothing needs it.
    assert (project / "alembic" / "env.py").exists()
    assert (project / "alembic" / "alembic.ini").exists()

    migration = _scheduler_migration(project)
    assert 'CREATE SCHEMA IF NOT EXISTS "scheduler"' in migration
    assert 'schema="scheduler"' in migration


def test_a_sqlite_scheduler_ships_an_unqualified_migration(
    project_factory: ProjectFactory,
) -> None:
    """Revisions come from the models, and the models drop the ``scheduler``
    schema on SQLite, which has none."""
    project = project_factory("base_with_scheduler_sqlite")
    assert '"alembic==' in (project / "pyproject.toml").read_text()

    migration = _scheduler_migration(project)
    assert '"job_execution"' in migration
    assert "CREATE SCHEMA" not in migration
    assert not re.search("(?<!ap)scheduler", migration.split("def upgrade")[1])


def test_adding_a_sqlite_scheduler_versions_it_like_init(
    project_factory: ProjectFactory,
) -> None:
    """Tables no revision describes fail the project's own drift check."""
    project = project_factory("base_with_database")
    where = ["--project-path", str(project), "--yes"]
    result = run_aegis_command("add", "scheduler", "--backend", "sqlite", *where)
    assert result.returncode == 0, f"add failed: {result.stderr}"
    assert '"job_execution"' in _scheduler_migration(project)
