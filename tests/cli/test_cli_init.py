"""The project each component leaves: its files, what they say, and none of
the files of a component it does not have."""

from pathlib import Path

import pytest

from tests.core._compose import render

from .conftest import ProjectFactory
from .test_utils import (
    assert_database_config_present,
    assert_db_file_structure,
    assert_file_contains,
    validate_project_structure,
)

CORE = [
    "pyproject.toml",
    "README.md",
    "Dockerfile",
    "docker-compose.yml",
    "Makefile",
    ".dockerignore",
    "app/__init__.py",
    "app/components/backend/main.py",
    "app/components/backend/hooks.py",
    "app/components/backend/middleware/__init__.py",
    "app/components/backend/startup/__init__.py",
    "app/components/backend/shutdown/__init__.py",
    "app/components/frontend/main.py",
    "app/core/config.py",
    "app/core/log.py",
    "app/entrypoints/webserver.py",
    "app/integrations/main.py",
    "app/services/__init__.py",
    "scripts/entrypoint.sh",
    "uv.lock",
]
DATABASE = ["app/core/db.py"]
SCHEDULER = [
    "app/entrypoints/scheduler.py",
    "app/components/scheduler/main.py",
    "tests/components/test_scheduler.py",
]
# Its history, where the jobs are kept in a database.
SCHEDULER_HISTORY = [
    "app/services/scheduler/__init__.py",
    "app/services/scheduler/scheduled_task_manager.py",
    "app/cli/tasks.py",
    "app/components/backend/api/scheduler.py",
]
WORKER = [
    "app/components/worker/queues/system.py",
    "app/components/worker/queues/load_test.py",
    "app/components/worker/tasks/simple_system_tasks.py",
    "app/components/worker/tasks/load_tasks.py",
    "app/components/worker/constants.py",
    "app/components/worker/registry.py",
    "app/components/worker/pools.py",
    "app/services/load_test/__init__.py",
    "app/services/load_test/worker/service.py",
    # Kept for projects that import the name it had before.
    "app/services/load_test_models.py",
    "app/components/backend/api/worker.py",
    "app/components/backend/api/models.py",
    "app/components/backend/api/routing.py",
]

SCHEDULER_MAIN = "app/components/scheduler/main.py"
SCHEDULER_SAYS = [
    ("pyproject.toml", '"apscheduler==3.10.4"'),
    (SCHEDULER_MAIN, "from apscheduler.schedulers.asyncio import AsyncIOScheduler"),
    (SCHEDULER_MAIN, "scheduler = ResilientScheduler("),
    (SCHEDULER_MAIN, "scheduler.add_job("),
    (SCHEDULER_MAIN, "def create_scheduler()"),
    (SCHEDULER_MAIN, 'logger.info("Starting {name} Scheduler")'),
]
HEALTH = "app/components/backend/startup/component_health.py"
ROUTING = "app/components/backend/api/routing.py"
SYSTEM_QUEUE = "app/components/worker/queues/system.py"


@pytest.mark.parametrize(
    ("stack", "has", "lacks", "says"),
    [
        ("base", [], [*DATABASE, *SCHEDULER, *SCHEDULER_HISTORY], []),
        (
            "base_with_scheduler",
            SCHEDULER,
            [*DATABASE, *SCHEDULER_HISTORY],
            SCHEDULER_SAYS,
        ),
        (
            "base_with_scheduler_sqlite",
            [*DATABASE, *SCHEDULER, *SCHEDULER_HISTORY],
            [],
            [
                *SCHEDULER_SAYS,
                ("pyproject.toml", '"sqlmodel>=0.0.14'),
                (SCHEDULER_MAIN, "from app.core.config import settings"),
                (SCHEDULER_MAIN, "replace_existing=True"),
            ],
        ),
        ("scheduler_and_database", [*DATABASE, *SCHEDULER], [], []),
        (
            "base_with_worker",
            WORKER,
            [],
            [
                ("pyproject.toml", '"arq==0.25.0"'),
                (
                    HEALTH,
                    "from app.services.system.health_worker import check_worker_health",
                ),
                (
                    HEALTH,
                    "register_health_check(ComponentName.WORKER, check_worker_health)",
                ),
                (HEALTH, "Worker component health check registered"),
                (ROUTING, "app.include_router(health.router"),
                (ROUTING, 'app.include_router(worker.router, prefix="/api/v1")'),
                (SYSTEM_QUEUE, "class WorkerSettings:"),
                (SYSTEM_QUEUE, "        system_health_check,\n"),
                (SYSTEM_QUEUE, "        cleanup_temp_files,\n"),
            ],
        ),
        (
            "base_with_database",
            DATABASE,
            SCHEDULER,
            [
                ("pyproject.toml", '"sqlmodel>='),
                ("pyproject.toml", '"sqlalchemy>='),
                ("pyproject.toml", '"aiosqlite>='),
            ],
        ),
    ],
)
def test_the_project_a_component_leaves(
    project_factory: ProjectFactory,
    stack: str,
    has: list[str],
    lacks: list[str],
    says: list[tuple[str, str]],
) -> None:
    project = project_factory(stack)
    assert validate_project_structure(project, [*CORE, *has]) == []
    assert [path for path in lacks if (project / path).exists()] == []
    for path, text in [("pyproject.toml", 'name = "{name}"'), *says]:
        assert_file_contains(project, path, text.replace("{name}", project.name))
    if "app/core/db.py" in has:
        assert_database_config_present((project / "app/core/config.py").read_text())
        assert_db_file_structure((project / "app/core/db.py").read_text())
    assert _templates_left(project) == []


def _templates_left(project: Path) -> list[Path]:
    """Its installed packages may ship templates of their own."""
    left = [*project.rglob("*.jinja"), *project.rglob("*.j2")]
    return [path for path in left if ".venv" not in path.parts]


@pytest.mark.parametrize("backend", ["memory", "sqlite"])
def test_the_code_alone_says_when_a_job_runs(backend: str) -> None:
    """Every start registers the jobs again as written: no setting to force it."""
    chosen = {
        "include_scheduler": True,
        "include_database": True,
        "scheduler_backend": backend,
    }
    main = render(f"{SCHEDULER_MAIN}.jinja", **chosen)
    config = render("app/core/config.py.jinja", **chosen)
    assert "SCHEDULER_FORCE_UPDATE" not in main + config
    assert "os.getenv" not in main
