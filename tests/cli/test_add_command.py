"""``aegis add``: components added to a project that is already there. And
what stops ``aegis remove`` as it does an add."""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
from packaging.version import Version

from aegis import __version__
from aegis.constants import ComponentNames
from aegis.core.components import COMPONENTS
from aegis.core.copier_manager import load_copier_answers
from aegis.core.selection import TYPED_AXES
from aegis.core.template_cleanup import project_env
from tests._git import git, repo

from ._project import (
    CARDS,
    MODALS,
    add_files_of,
    answers_only,
    dependencies_of,
    done_on,
    run_on,
    services_of,
)
from .conftest import ProjectFactory
from .test_utils import (
    format_file_like_regen,
    run_aegis_command,
    strip_ansi_codes,
)

# A project from another minor version than this CLI's.
OTHER_MINOR = f"{Version(__version__).major}.{Version(__version__).minor + 1}.0"


# What stops it, before anything is written --------------------------------


@pytest.mark.parametrize("verb", ["add", "remove"])
@pytest.mark.parametrize("path", [".", "nonexistent"])
def test_a_directory_copier_did_not_make_is_refused(
    tmp_path: Path, path: str, verb: str
) -> None:
    project = (tmp_path / path).resolve()
    result = run_on(project, verb, "scheduler")
    assert result.returncode == 1
    said = f"Project at {project} was not generated with Copier."
    assert result.stderr.splitlines()[0] == said


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("nope", ["Unknown component: nope"]),
        ("scheduler,,database", ["Empty component name is not allowed"]),
        (
            "worker[dramatq]",
            [
                "Invalid component format: Unknown value 'dramatq' in worker[...] "
                "syntax. Valid backend: arq, dramatiq, taskiq."
            ],
        ),
        (
            "worker[bogus]",
            [
                "Invalid component format: Unknown value 'bogus' in worker[...] "
                "syntax. Valid backend: arq, dramatiq, taskiq."
            ],
        ),
        (
            "scheduler[bogus]",
            [
                "Invalid component format: Unknown value 'bogus' in scheduler[...] "
                "syntax. Valid backend: memory, postgres, sqlite."
            ],
        ),
        (
            "scheduler[bogus] --backend memory",
            [
                "Invalid component format: Unknown value 'bogus' in scheduler[...] "
                "syntax. Valid backend: memory, postgres, sqlite."
            ],
        ),
        # Brackets the component does not take, for the reason init gives.
        (
            "redis[foo]",
            ["Invalid component format: Unknown value 'foo' in redis[...] syntax."],
        ),
        (
            "ingress[foo]",
            ["Invalid component format: Unknown value 'foo' in ingress[...] syntax."],
        ),
        (
            "database[bogus]",
            [
                "Invalid component format: Unknown value 'bogus' in database[...] "
                "syntax. Valid engine: neon, postgres, sqlite."
            ],
        ),
        (
            "scheduler,redis[foo]",
            ["Invalid component format: Unknown value 'foo' in redis[...] syntax."],
        ),
        (
            "",
            [
                "Error: components argument is required (or use --interactive)",
                "   Usage: aegis add scheduler,worker",
                "   Or: aegis add --interactive",
            ],
        ),
        (
            "scheduler --backend invalid",
            [
                "Invalid scheduler backend: 'invalid'",
                "   Valid options: memory, sqlite, postgres",
            ],
        ),
        # As at init: no server of any kind.
        (
            "inference[no_chat]",
            [
                "inference[no_chat] runs no chat model server, and with no other "
                "server it runs nothing: add one (embeddings, kokoro_fastapi or "
                "speaches), or leave the inference component out."
            ],
        ),
    ],
)
def test_a_request_that_is_refused(tmp_path: Path, asked: str, said: list[str]) -> None:
    result = run_on(answers_only(tmp_path), "add", *asked.split())
    assert result.returncode == 1
    assert result.stderr.splitlines() == said
    assert "Components to add:" not in result.stdout
    assert "Auto-added dependencies:" not in result.stdout
    assert "overrides --backend" not in result.stdout
    assert load_copier_answers(tmp_path) == {}


@pytest.mark.parametrize(
    ("asked", "component"),
    [
        ("scheduler", "scheduler"),
        ("database", "database"),
        # The brackets it does take are not refused.
        ("database[sqlite]", "database"),
        ("database[postgres]", "database"),
        ("database[neon]", "database"),
    ],
)
def test_a_component_already_there_is_not_added_again(
    tmp_path: Path, asked: str, component: str
) -> None:
    """In a project that does not say its version, which is not gated."""
    project = answers_only(tmp_path, **{f"include_{component}": True})
    assert done_on(project, "add", asked)[-2:] == [
        f"Already enabled: {component}",
        "All requested components are already enabled!",
    ]


@pytest.mark.parametrize(
    ("component", "choice"),
    [
        (component, choice)
        for component in (ComponentNames.SCHEDULER, ComponentNames.WORKER)
        for choice in TYPED_AXES[component].choices
    ],
)
def test_add_accepts_every_typed_axis_choice(
    tmp_path: Path, component: str, choice: str
) -> None:
    """Every choice in TYPED_AXES for scheduler and worker is accepted by add."""
    answers: dict[str, bool] = {f"include_{component}": True}
    if component == ComponentNames.WORKER:
        answers["include_redis"] = True
    project = answers_only(tmp_path, **answers)
    expected = "redis, worker" if component == ComponentNames.WORKER else component
    assert done_on(project, "add", f"{component}[{choice}]")[-2:] == [
        f"Already enabled: {expected}",
        "All requested components are already enabled!",
    ]


@pytest.mark.parametrize(
    ("verb", "part", "there", "last"),
    [
        ("add", "scheduler", True, "All requested components are already enabled!"),
        ("remove", "scheduler", False, "No components to remove!"),
        ("add-service", "blog", True, "All requested services are already enabled!"),
        ("remove-service", "blog", False, "No services to remove!"),
    ],
)
def test_another_minor_version_is_refused_unless_forced(
    tmp_path: Path, verb: str, part: str, there: bool, last: str
) -> None:
    """An add across versions wrote today's files beside the project's older
    ones, and every migration failed."""
    answers = {"_template_version": OTHER_MINOR, f"include_{part}": there}
    project = repo(answers_only(tmp_path, **answers))

    refused = run_on(project, verb, part)
    assert refused.returncode == 1
    assert "Minor version mismatch - review recommended" in refused.stderr

    said = done_on(project, verb, part, "--force")
    warned = f"(CLI: {__version__}, Project: {OTHER_MINOR})"
    assert f"Warning: Forcing through version mismatch {warned}" in said
    assert said[-1] == last


def test_interactive_asks_for_what_is_not_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr("typer.confirm", lambda text, **_: bool(asked.append(text)))
    project = answers_only(tmp_path, include_scheduler=True)

    said = done_on(project, "add", "--interactive")

    assert "  scheduler - Already enabled" in said
    assert said[-1] == "No components selected"
    assert len(asked) == len(ComponentNames.INFRASTRUCTURE_ORDER) - 1
    assert f"  Add {COMPONENTS['scheduler'].description}?" not in asked


def test_help_says_what_it_takes() -> None:
    result = run_aegis_command("add", "--help")
    assert result.success
    shown = strip_ansi_codes(result.stdout)
    assert "Add components to an existing Aegis Stack project." in shown
    assert "aegis add scheduler" in shown
    assert "aegis add worker,database" in shown
    for option, short in (("--backend", "-b"), ("--force", "-f")):
        assert re.search(rf"{option}\s+{short}\s", shown), option


# What it brings -----------------------------------------------------------

SUCCESS = "Components added successfully!"
SPEECH = "app/core/speech_settings.py"


@pytest.mark.parametrize(
    ("requests", "said", "answers", "services", "dependencies", "files"),
    [
        pytest.param(
            ["scheduler"],
            SUCCESS,
            {
                "include_scheduler": True,
                "scheduler_backend": "memory",
                "include_database": False,
            },
            {"scheduler"},
            {"apscheduler"},
            {
                "app/entrypoints/scheduler.py": "",
                "tests/components/test_scheduler.py": "",
                "tests/services/test_component_integration.py": "",
                "tests/services/test_health_logic.py": "",
            },
            id="scheduler",
        ),
        # A backend that keeps its jobs brings the database.
        pytest.param(
            ["scheduler[sqlite] --backend memory"],
            "Bracket syntax 'scheduler[sqlite]' overrides --backend memory",
            {
                "include_scheduler": True,
                "scheduler_backend": "sqlite",
                "include_database": True,
                "database_engine": "sqlite",
            },
            {"scheduler"},
            {"apscheduler", "sqlmodel"},
            {"app/services/scheduler/models.py": "", "app/cli/tasks.py": ""},
            id="scheduler-sqlite",
        ),
        pytest.param(
            ["database"],
            SUCCESS,
            {"include_database": True, "database_engine": "sqlite"},
            set(),
            {"sqlmodel", "sqlalchemy", "aiosqlite"},
            {"app/core/db.py": "", "tests/conftest.py": "def db_session("},
            id="database",
        ),
        pytest.param(
            ["scheduler,database"],
            SUCCESS,
            {
                "include_scheduler": True,
                "include_database": True,
                "database_engine": "sqlite",
            },
            {"scheduler"},
            {"apscheduler", "sqlmodel"},
            {"app/entrypoints/scheduler.py": "", "app/core/db.py": ""},
            id="two",
        ),
        pytest.param(
            ["scheduler", "database"],
            SUCCESS,
            {"include_scheduler": True, "include_database": True},
            set(),
            {"apscheduler", "sqlmodel"},
            {"app/entrypoints/scheduler.py": "", "app/core/db.py": ""},
            id="one-then-the-other",
            marks=pytest.mark.slow,
        ),
        pytest.param(
            ["worker"],
            "Auto-added dependencies: redis",
            {"include_worker": True, "include_redis": True},
            {"redis", "worker-system", "worker-load-test"},
            {"arq", "redis"},
            {
                "app/components/worker/__init__.py": "",
                "app/components/worker/pools.py": "",
                "app/components/worker/registry.py": "",
                "app/components/worker/queues/system.py": "",
                "app/components/worker/queues/load_test.py": "",
                "app/components/worker/tasks/load_tasks.py": "",
                "app/services/load_test/__init__.py": "",
                "app/services/load_test/worker/service.py": "",
                # The package's old name, kept for what imports it.
                "app/services/load_test_models.py": "",
                "tests/api/test_worker_endpoints.py": "",
                "tests/services/test_worker_health_registration.py": "",
                "app/components/backend/startup/component_health.py": (
                    "check_worker_health"
                ),
                "app/components/frontend/overseer/cards.py": "WorkerCard",
                f"{CARDS}/__init__.py": "WorkerCard",
                f"{CARDS}/worker_card.py": "class WorkerCard",
                ".claude/skills/add-background-job/SKILL.md": "",
            },
            id="worker",
        ),
        # Each is an empty file in a project without it, which is the
        # template's own and not the user's: it has to be filled in.
        pytest.param(
            ["ingress"],
            SUCCESS,
            {"include_ingress": True},
            {"traefik"},
            set(),
            {
                "docker-compose.prod.yml": "services:",
                ".env.deploy.example": "DEPLOY_HOST=",
                "scripts/server-setup.sh": "docker",
                "Makefile": "docker-compose.prod.yml",
            },
            id="ingress",
        ),
        # The bracket's placement is the answer, and ollama_mode follows it.
        pytest.param(
            ["inference[docker]"],
            SUCCESS,
            {
                "include_inference": True,
                "inference_placement": "docker",
                "ollama_mode": "docker",
            },
            {"ollama"},
            set(),
            {"app/components/inference/ollama.py": ""},
            id="inference",
        ),
        # Each server beside the model's is an answer of its own.
        pytest.param(
            ["inference[docker,kokoro_fastapi]"],
            SUCCESS,
            {"inference_speech": "kokoro_fastapi"},
            {"ollama", "kokoro-fastapi"},
            set(),
            {
                "app/services/system/health_speech.py": "",
                SPEECH: '"http://kokoro-fastapi:8880/v1"',
            },
            id="inference-speech",
        ),
        # And is taken by an inference that is already there, whose placement
        # says where the app reaches it.
        pytest.param(
            ["inference[llamacpp]", "inference[kokoro_fastapi]"],
            SUCCESS,
            {"inference_speech": "kokoro_fastapi", "inference_engine": "llamacpp"},
            set(),
            set(),
            {
                "app/services/system/health_speech.py": "",
                SPEECH: '"http://host.docker.internal:8880/v1"',
            },
            id="speech-later",
        ),
        pytest.param(
            ["inference", "inference[speaches]"],
            SUCCESS,
            {"inference_hearing": "speaches"},
            {"speaches"},
            set(),
            {SPEECH: '"http://speaches:8000/v1"'},
            id="hearing-later",
        ),
        pytest.param(
            ["inference", "inference[embeddings]"],
            SUCCESS,
            {"inference_embeddings": "embeddings"},
            {"embeddings"},
            set(),
            {SPEECH: '"http://embeddings:8080"'},
            id="embeddings-later",
        ),
        # No container: it runs as ``<app> mcp``.
        pytest.param(
            ["mcp"],
            SUCCESS,
            {"include_mcp": True},
            set(),
            {"fastmcp"},
            {
                "app/components/mcp/server.py": "",
                "app/cli/mcp_cli.py": "",
                "tests/components/test_mcp.py": "",
                "app/core/config.py": "MCP_TOOLS",
            },
            id="mcp",
        ),
        pytest.param(
            ["storage"],
            SUCCESS,
            {"include_storage": True},
            {"seaweedfs"},
            set(),
            {
                "app/components/storage/s3.py": "",
                f"{CARDS}/storage_card.py": "",
                f"{MODALS}/storage_modal.py": "",
            },
            id="storage",
        ),
        pytest.param(
            ["browser"],
            SUCCESS,
            {"include_browser": True},
            {"browser"},
            {"playwright"},
            {
                "app/components/browser/client.py": "",
                "app/components/browser/settings.py": "",
                "app/components/browser/health.py": "",
                "tests/components/test_browser.py": "",
                "app/core/config.py": "BrowserSettings",
            },
            id="browser",
        ),
        # It keeps its runs in a database; its container is only for dev.
        pytest.param(
            ["runner"],
            SUCCESS,
            {"include_runner": True, "include_database": True},
            set(),
            {"sqlmodel"},
            {
                "app/components/runner/runs.py": "",
                "app/components/runner/client.py": "",
                "app/components/runner/health.py": "",
                "app/components/backend/api/runner.py": "",
                "app/cli/runner.py": "",
                f"{CARDS}/runner_card.py": "",
                f"{MODALS}/runner_modal.py": "",
                "tests/components/test_runner.py": "",
                "tests/components/test_runner_health.py": "",
                "tests/components/frontend/test_runner_modal.py": "",
                "alembic/versions/001_runner.py": "",
                "docker-compose.dev.yml": "\n  runner:\n",
            },
            id="runner",
        ),
    ],
)
def test_what_a_component_brings(
    project_factory: ProjectFactory,
    requests: list[str],
    said: str,
    answers: dict[str, Any],
    services: set[str],
    dependencies: set[str],
    files: dict[str, str],
) -> None:
    """The last of ``requests`` on a base project: the answers it records,
    the services it adds to compose, what it installs, and its files, each
    with the text it has to hold."""
    project = project_factory("base")
    *first, request = requests
    for each in first:
        done_on(project, "add", each)
    before, ran = load_copier_answers(project), services_of(project).keys()
    assert not answers.items() <= before.items()

    assert said in done_on(project, "add", *request.split())

    assert answers.items() <= load_copier_answers(project).items()
    assert services_of(project).keys() - ran == services
    assert dependencies <= dependencies_of(project)
    for path, text in files.items():
        assert text in (project / path).read_text(), path


def test_deploy_reaches_docker_only_through_its_proxy(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base")

    done_on(project, "add", "deploy")

    answers = load_copier_answers(project)
    assert (answers["include_deploy"], answers["deploy_target"]) == (True, "compose")
    assert (project / "app/components/deploy/__init__.py").is_file()
    mounted = {
        name
        for name, service in services_of(project).items()
        if "/var/run/docker.sock" in str(service.get("volumes"))
    }
    assert mounted == {"socket-proxy"}


def test_a_postgres_scheduler_brings_its_database_and_schema(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base")

    done_on(project, "add", "scheduler", "--backend", "postgres")

    answers = load_copier_answers(project)
    assert answers["include_scheduler"] is True
    assert answers["include_database"] is True
    assert answers["database_engine"] == "postgres"
    # The revision is derived from the model, so the model has to carry the
    # schema; it renders before the database component is added.
    models = (project / "app/services/scheduler/models.py").read_text()
    assert '{"schema": "scheduler"}' in models
    [revision] = (project / "alembic/versions").glob("*_scheduler.py")
    content = revision.read_text()
    assert 'CREATE SCHEMA IF NOT EXISTS "scheduler"' in content
    # The format pass that settles the quotes may have failed.
    assert re.search(
        r'create_table\(\s*"job_execution".*?schema="scheduler"',
        content.replace("'", '"'),
        re.DOTALL,
    )


@pytest.mark.parametrize(
    ("asked", "expected_db_engine", "expected_provider", "expected_scheduler_backend"),
    [
        ("database[postgres]", "postgres", None, None),
        ("database[neon]", "postgres", "neon", None),
        ("database", "sqlite", None, None),
        ("database[sqlite]", "sqlite", None, None),
        ("scheduler,database[postgres]", "postgres", None, "postgres"),
        ("scheduler[postgres],database[neon]", "postgres", "neon", "postgres"),
        # A database no one named, brought by what was.
        ("scheduler,secrets", "sqlite", None, "sqlite"),
    ],
)
def test_database_bracket_engine_and_provider_in_add(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asked: str,
    expected_db_engine: str,
    expected_provider: str | None,
    expected_scheduler_backend: str | None,
) -> None:
    """Issue #2605: database[postgres] / database[neon] honour the requested engine and provider."""
    from aegis.commands import add as add_mod
    from aegis.core.manual_updater import UpdateResult

    project = repo(answers_only(tmp_path))
    recorded: dict[str, dict[str, Any]] = {}

    class _StubUpdater:
        def __init__(self, target: Path) -> None:
            self.target = target

        def add_component(
            self,
            component_name: str,
            component_data: dict[str, Any] | None = None,
            **_kwargs: Any,
        ) -> UpdateResult:
            recorded[component_name] = dict(component_data or {})
            return UpdateResult(
                success=True,
                component=component_name,
            )

    monkeypatch.setattr(add_mod, "ManualUpdater", _StubUpdater)
    monkeypatch.setattr(add_mod, "validate_database_is_free", lambda _p: None)

    done_on(project, "add", asked, "--yes")

    assert "database" in recorded
    assert recorded["database"]["database_engine"] == expected_db_engine
    if expected_provider is not None:
        assert recorded["database"].get("postgres_provider") == expected_provider
    else:
        assert "postgres_provider" not in recorded["database"]
    if expected_scheduler_backend is not None:
        assert recorded["scheduler"]["scheduler_backend"] == expected_scheduler_backend


def test_scheduler_and_database_bracket_engine_mismatch_is_refused(
    tmp_path: Path,
) -> None:
    """Issue #2605: scheduler[postgres],database[sqlite] is refused before writing anything."""
    project = repo(answers_only(tmp_path))
    result = run_on(project, "add", "scheduler[postgres],database[sqlite]", "--yes")
    assert result.returncode == 1
    assert "Cannot use scheduler backend 'postgres'" in result.stderr
    assert "engine is 'sqlite'" in result.stderr
    assert load_copier_answers(tmp_path) == {}


@pytest.mark.parametrize(
    ("asked", "backend", "launcher", "queue_marker"),
    [
        (
            "worker[arq]",
            "arq",
            "from arq.worker import",
            "arq_hooks.for_queue(",
        ),
        ("worker[taskiq]", "taskiq", "from taskiq.cli", "broker.task"),
        ("worker[dramatiq]", "dramatiq", "from dramatiq import cli", "dramatiq.actor"),
        # The answer is written at init whatever the choice, so a project can
        # hold one before it has a worker.
        ("worker", "taskiq", "from taskiq.cli", "broker.task"),
    ],
)
def test_the_worker_launched_is_the_backend_installed(
    project_factory: ProjectFactory,
    asked: str,
    backend: str,
    launcher: str,
    queue_marker: str,
) -> None:
    """The entrypoint crash-loops when it launches a runner the project never
    installed, and a make target or poe task is the same crash one command
    further from the container."""
    project = project_factory("base")
    if asked == "worker":
        answers = project / ".copier-answers.yml"
        text = answers.read_text()
        assert "worker_backend: arq" in text
        answers.write_text(
            text.replace("worker_backend: arq", "worker_backend: taskiq")
        )

    done_on(project, "add", asked)

    assert load_copier_answers(project)["worker_backend"] == backend
    assert backend in dependencies_of(project)
    started = "python -m app.entrypoints.worker"
    assert started in (project / "scripts/entrypoint.sh").read_text()
    assert launcher in (project / "app/entrypoints/worker.py").read_text()
    # Its own CLI fails on Python 3.14.
    for name in ("scripts/entrypoint.sh", "Makefile", "pyproject.toml"):
        assert "python -m arq" not in (project / name).read_text(), name
    worker = project / "app/components/worker"
    assert queue_marker in (worker / "queues/system.py").read_text()
    # Each file is the backend's own, under the one name.
    for path in (worker / "pools.py", project / "app/components/backend/api/worker.py"):
        text = path.read_text().lower()
        named = {other for other in ("taskiq", "dramatiq") if other in text}
        assert named == {backend} - {"arq"}, path
    # arq has neither: its queues carry the hooks.
    for name in ("broker.py", "middleware.py"):
        assert (worker / name).exists() is (backend != "arq"), name
    suffixes = ("_arq", "_dramatiq", "_taskiq")
    assert not [p for p in (project / "app").rglob("*.py") if p.stem.endswith(suffixes)]


# What it changes in what is there -----------------------------------------


def test_another_engine_moves_the_local_provider_with_it(
    project_factory: ProjectFactory,
) -> None:
    """``ai[ollama]`` brings inference, on the host: without that answer
    every Ollama gate stays off. ``add inference[llamacpp]`` then moves the
    project to llama.cpp: the provider follows, the placement it named
    nothing about stays, and the files that branch on the engine re-render."""
    project = project_factory("base")
    done_on(project, "add-service", "ai[ollama,sqlite]")
    answers = load_copier_answers(project)
    assert answers["include_inference"] is True
    assert answers["inference_placement"] == "host"
    assert answers["ollama_mode"] == "host"

    done_on(project, "add", "inference[llamacpp]")

    answers = load_copier_answers(project)
    assert answers["inference_engine"] == "llamacpp"
    assert answers["ai_providers"] == "llamacpp"
    assert answers["inference_placement"] == "host"
    settings = (project / SPEECH).read_text()
    assert 'INFERENCE_ENGINE: str = "llamacpp"' in settings
    assert "LLAMACPP_BASE_URL" in settings


def test_a_database_added_later_brings_mcp_its_record(
    project_factory: ProjectFactory,
) -> None:
    """mcp keeps its activity only with a database: adding one brings its
    record files and its migration, and removing it takes the files away
    again. Deploy's history rides the same rule."""
    project = project_factory("base")
    add_files_of(project, "mcp")
    record = project / "app/components/mcp/activity.py"
    assert not record.exists()

    done_on(project, "add", "database")

    assert record.is_file()
    assert list((project / "alembic/versions").glob("*_mcp.py"))

    done_on(project, "remove", "database")

    assert not record.exists()
    assert not (project / "tests/components/test_mcp_activity.py").exists()


def test_auth_added_later_gives_mcp_tokens_their_owner(
    project_factory: ProjectFactory,
) -> None:
    """mcp's tokens come with the database, the operator's without auth:
    adding auth later keeps the token files, renders their auth variant,
    and links the table's owner to ``user`` in a new revision."""
    project = project_factory("base_with_database")
    done_on(project, "add", "mcp")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "mcp")
    cli = project / "app/cli/mcp_tokens_cli.py"
    mcp = project / "app/components/mcp"
    token_files = [mcp / "tokens.py", mcp / "models/tokens.py", cli]
    assert all(path.is_file() for path in token_files)
    assert "--email" not in cli.read_text()

    done_on(project, "add-service", "auth")

    assert all(path.is_file() for path in token_files)
    assert "--email" in cli.read_text()
    revisions = (project / "alembic/versions").glob("*.py")
    assert any("fk_mcp_token_user_id" in path.read_text() for path in revisions)


def test_secrets_brings_its_own_migration_and_key(
    project_factory: ProjectFactory,
) -> None:
    """A component that owns a table gets its revision on ``add``, as
    ``init`` would have made it, and ``.env`` gets an ENCRYPTION_KEY."""
    project = project_factory("base_with_database")

    done_on(project, "add", "secrets")

    [revision] = (project / "alembic/versions").glob("*_secrets.py")
    # Written after the add's format pass would leave it failing the
    # project's own lint, as init never does.
    lint = subprocess.run(
        ["uv", "run", "ruff", "check", str(revision)],
        cwd=project,
        capture_output=True,
        text=True,
        env=project_env(),
    )
    assert lint.returncode == 0, lint.stdout + lint.stderr
    env = (project / ".env").read_text()
    assert re.search(r"^ENCRYPTION_KEY=.+$", env, re.MULTILINE)


def test_htmx_leaves_the_flet_frontend_as_it_was(
    project_factory: ProjectFactory,
) -> None:
    """``main.py`` is a shared file the add renders again: nothing in it
    changes, so it must be the bytes init wrote, or every add leaves
    cosmetic drift, like an unused import back that init had stripped.

    It is first put through the regen's own format, as init's ``make fix``
    can fail under load, and this is about the add's drift.
    """
    project = project_factory("base")
    frontend = project / "app/components/frontend"
    format_file_like_regen(frontend / "main.py", project)
    before = {name: (frontend / name).read_text() for name in ("main.py", "theme.py")}
    assert not load_copier_answers(project).get("include_htmx")

    done_on(project, "add", "htmx")

    assert load_copier_answers(project)["include_htmx"] is True
    assert {name: (frontend / name).read_text() for name in before} == before
    assert "htmx" not in before["main.py"]
    assert "web_frontend" not in before["main.py"]
