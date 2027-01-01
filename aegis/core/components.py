"""
Component registry and specifications for Aegis Stack.

This module defines all available components, their dependencies, and metadata
used for project generation and validation.
"""

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from ..constants import (
    AnswerKeys,
    ComponentNames,
    DeployTargets,
    InferenceEmbeddings,
    InferenceEngines,
    InferenceHearing,
    InferencePlacement,
    InferenceSpeech,
    OllamaMode,
    SecretsBackends,
    StorageBackends,
    WorkerBackends,
)
from .component_files import SCHEDULER_PERSISTENCE
from .file_manifest import FileManifest
from .migration_generator import (
    DATABASE_MIGRATIONS,
    DEPLOY_MIGRATION,
    MCP_MIGRATION,
    RUNNER_MIGRATION,
    SCHEDULER_MIGRATION,
    SECRETS_MIGRATION,
)
from .option_spec import OptionMode, OptionSpec
from .plugins.spec import PartCategory, PluginKind, PluginSpec, ReadmeWiring


def _worker_backend_post_render(project_path: Path, answers: dict[str, Any]) -> None:
    """Resolve worker backend variant files to their canonical names.

    Adapter between the generic ``PluginSpec.post_render`` signature and
    ``post_gen_tasks.cleanup_worker_backend_files``, which holds the real
    rename/strip logic and is shared with the init path. Imported lazily:
    ``post_gen_tasks`` imports from this module, so a top-level import
    would close a cycle.
    """
    from .post_gen_tasks import cleanup_worker_backend_files

    cleanup_worker_backend_files(
        project_path,
        str(answers.get(AnswerKeys.WORKER_BACKEND, WorkerBackends.ARQ)),
    )


class ComponentType(Enum):
    """Component type classifications.

    Anything non-CORE is optional: prompted by the interactive flows,
    addable/removable via ``aegis add``/``aegis remove``. Consumers that
    mean "optional" must filter on ``!= CORE``, never on one specific
    optional type.
    """

    CORE = "core"  # Always included (backend, frontend)
    INFRASTRUCTURE = "infra"  # Redis, workers - foundation for services to use
    FRONTEND = "frontend"  # Optional UI layers (htmx web frontend)


class SchedulerBackend(str, Enum):
    """Scheduler backend options for task persistence."""

    MEMORY = "memory"  # In-memory (no persistence, default)
    SQLITE = "sqlite"  # SQLite database (requires database component)
    POSTGRES = "postgres"  # PostgreSQL (requires a postgres database)


# Core components that are always included in every project
CORE_COMPONENTS = ["backend", "frontend"]


@dataclass(kw_only=True)
class ComponentSpec(PluginSpec):
    """Component-flavoured PluginSpec — back-compat alias for pre-R2 callers.

    Subclasses ``PluginSpec`` and pins ``kind`` to ``COMPONENT`` by default.
    Legacy field names ``requires`` / ``recommends`` continue to work for
    *read* access via the property aliases on ``PluginSpec``; constructions
    in this file use the canonical ``required_components`` /
    ``recommended_components`` names. R2 of the plugin system refactor.

    ``kw_only=True`` is required: ``PluginSpec`` has a required ``kind`` field
    followed by defaulted fields, and overriding ``kind`` with a default in
    this subclass would otherwise violate the "required field after default"
    dataclass rule. Pre-R2 callers all used keyword construction (verified
    by AST scan), so no real call sites are affected.
    """

    kind: PluginKind = PluginKind.COMPONENT


# Component registry - single source of truth
# Deploy's nightly off-site copy of the scheduled backup, and the restore
# drill's checks on it, with their tests.
OFFSITE_FILES = [
    "app/services/system/offsite.py",
    "app/components/deploy/drill.py",
    "app/cli/deploy_drill.py",
    "tests/services/test_offsite_backup.py",
    "tests/components/test_restore_drill_check.py",
]

# The nightly read of an outside system into the twin, with its test: the
# database keeps it and the scheduler runs it.
OUTSIDE_READ_FILES = [
    "app/services/system/supabase_twin.py",
    "tests/services/test_supabase_twin.py",
]

MCP_SIGN_IN_FILES = [
    "app/components/mcp/oauth.py",
    "app/components/web_frontend/routes/mcp_connect.py",
    "app/components/web_frontend/templates/pages/auth/connect.html",
    "app/components/web_frontend/templates/pages/connected_apps.html",
    "tests/components/test_mcp_oauth.py",
    "tests/web/test_connected_apps.py",
]


COMPONENTS: dict[str, ComponentSpec] = {
    "backend": ComponentSpec(
        readme=ReadmeWiring(
            reach="FastAPI on PORT (default 8000); OpenAPI docs at /docs",
            env_groups=["APPLICATION SETTINGS"],
        ),
        name="backend",
        category=PartCategory.COMPUTE,
        tier=1,
        page="server",
        depends_on=["database", "queue", "cache", "storage", "inference", "browser"],
        hosts=True,
        order=10,
        docs_path="components/backend",
        type=ComponentType.CORE,
        description="FastAPI on uvicorn or granian, lifecycle hooks, in-memory request metrics, API load testing for every route",
        long_description=(
            "A FastAPI application serving your API, async from the ground "
            "up: typed routes, automatic OpenAPI docs, health checks, and a "
            "test suite already covering all of it."
        ),
        pyproject_deps=["fastapi==0.144.0", "uvicorn==0.35.0"],
        docker_services=["webserver"],
        template_files=["app/components/backend/"],
        # backend is a CORE component; never cleaned up.
    ),
    "frontend": ComponentSpec(
        readme=ReadmeWiring(
            reach="Flet dashboard at /dashboard",
            env_groups=["APPLICATION SETTINGS"],
        ),
        name="frontend",
        category=PartCategory.APP,
        order=30,
        docs_path="components/frontend",
        type=ComponentType.CORE,
        description="Flet, ships with the Overseer system dashboard",
        long_description=(
            "A Flet dashboard showing live system health and the status of "
            "every component you pick here, ready to grow into your own "
            "views. Python end to end, no JavaScript build chain."
        ),
        pyproject_deps=["flet==0.28.3"],
        template_files=["app/components/frontend/"],
        # frontend is a CORE component; never cleaned up.
    ),
    "worker": ComponentSpec(
        readme=ReadmeWiring(
            mention="a worker",
            reach="`make logs-worker`; tasks under app/components/worker/tasks",
            env_groups=["WORKER SETTINGS"],
        ),
        name="worker",
        category=PartCategory.COMPUTE,
        tier=1,
        depends_on=["queue", "database"],
        consumes=["queue"],
        order=50,
        docs_path="components/worker",
        type=ComponentType.INFRASTRUCTURE,
        description="Pluggable Arq, Taskiq, or Dramatiq",
        long_description=(
            "Background task processing with your choice of backend: arq "
            "(the default), Dramatiq, or TaskIQ. Offload slow work like "
            "emails, exports, and third-party API calls so requests stay "
            "fast. Runs on Redis, which is added automatically."
        ),
        required_components=["redis"],  # Hard dependency
        pyproject_deps=["arq==0.25.0"],
        docker_services=["worker-system", "worker-load-test"],
        template_files=["app/components/worker/"],
        marker_path="app/components/worker",
        files=FileManifest(
            # Mirrors cleanup_components() lines 316-333 (worker NOT enabled).
            # task_history_section.py is intentionally NOT here — cleanup
            # leaves it. worker_taskiq.py IS here — cleanup removes it.
            primary=[
                "app/components/worker",
                "app/entrypoints/worker.py",
                # arq-only: removed for taskiq and dramatiq by
                # cleanup_worker_backend_files (see ARQ_ONLY_FILES).
                "tests/components/test_worker_entrypoint.py",
                ".claude/skills/add-background-job",
                "app/cli/load_test.py",
                "app/cli/load_test_display.py",
                # The worker subpackage of the load_test service, including
                # the ``service_<backend>.py`` variants Pattern D resolves
                # to ``service.py`` at generation. The api/ and common/
                # subpackages stay — they back the API load tests.
                "app/services/load_test/worker",
                # Legacy flat service (pre-package layout); only exists in
                # projects generated by older templates.
                "app/services/load_test.py",
                "app/services/load_test_models.py",
                "app/services/load_test_workloads.py",
                "tests/services/test_load_test_models.py",
                "tests/services/test_worker_load_test_runs.py",
                "tests/services/test_load_test_workloads.py",
                "tests/services/test_load_test_service.py",
                "tests/services/test_worker_health_registration.py",
                "tests/services/test_queue_status.py",
                "app/services/system/health_worker.py",
                "app/services/system/health_worker_taskiq.py",
                "app/services/system/health_worker_dramatiq.py",
                "app/services/system/health_worker_rules.py",
                "app/components/backend/api/worker.py",
                "app/components/backend/api/worker_taskiq.py",
                "app/components/backend/api/worker_load_test.py",
                # Entirely-gated stubs (templates wrapped in
                # ``{% if include_worker %}``). Without these here the
                # files render as 0-byte stubs at init and confuse a
                # later ``aegis add-component worker`` — see #686.
                "app/components/backend/api/worker_dramatiq.py",
                "app/components/backend/api/events.py",
                "tests/components/test_worker_events.py",
                "tests/components/test_worker_redis_keys.py",
                "tests/components/test_worker_task_history.py",
                "tests/components/test_worker_runtime.py",
                "tests/components/test_worker_system_tasks.py",
                "app/components/worker/patterns.py",
                "app/components/worker/queue_once.py",
                "tests/components/test_worker_patterns.py",
                "tests/components/_jobs_over_items.py",
                "tests/services/test_ui_worker.py",
                "app/core/queue_workers.py",
                "tests/test_queue_workers.py",
                "tests/api/test_worker_endpoints.py",
                "app/components/frontend/dashboard/cards/worker_card.py",
                "app/components/frontend/dashboard/modals/worker_modal",
                # Worker-only modal section (imported solely by worker_modal);
                # part of the worker footprint so add/remove cover it.
                "app/components/frontend/dashboard/modals/task_history_section.py",
                "app/components/backend/api/task_history.py",
            ],
            extras={
                # The Overseer page's and the maps' queue tests: need the
                # web frontend too.
                AnswerKeys.HTMX: [
                    "tests/web/test_overseer_worker.py",
                    "tests/web/test_overseer_queue.py",
                    "tests/web/test_overseer_worker_load_tests.py",
                ],
            },
        ),
        # Pattern D: the templates ship every backend's implementation side
        # by side (``pools_arq.py`` / ``pools_dramatiq.py`` /
        # ``pools_taskiq.py``); choosing one means renaming it onto the
        # canonical name and deleting the rest. A rename is not expressible
        # as a file list or a render diff, so it rides the post_render
        # escape hatch — see PluginSpec.post_render (aegis-stack#921).
        post_render=_worker_backend_post_render,
    ),
    "scheduler": ComponentSpec(
        readme=ReadmeWiring(
            mention="a scheduler",
            reach="Runs as its own service; jobs listed on the dashboard",
            cli_groups=["tasks"],
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="scheduler",
        category=PartCategory.COMPUTE,
        tier=1,
        depends_on=["database", "queue"],
        order=60,
        docs_path="components/scheduler",
        type=ComponentType.INFRASTRUCTURE,
        description="APScheduler with persistent jobs",
        long_description=(
            "Background task scheduling and cron jobs using APScheduler. "
            "Run periodic work like cleanups, reports, and health checks "
            "on a schedule. Optional database persistence keeps job "
            "history and survives restarts."
        ),
        pyproject_deps=["apscheduler==3.10.4"],
        docker_services=["scheduler"],
        template_files=["app/components/scheduler.py", "app/entrypoints/scheduler.py"],
        marker_path="app/components/scheduler",
        # job_execution history table (Postgres ``scheduler`` schema). Only
        # generated when scheduler_backend != memory — see
        # get_services_needing_migrations().
        migrations=[SCHEDULER_MIGRATION],
        # Backend choice is meaningless without the scheduler; revert it on
        # removal so a later re-add starts from the default rather than
        # inheriting a stale postgres/sqlite selection (aegis-stack#921).
        reset_answers_on_remove={
            AnswerKeys.SCHEDULER_BACKEND: StorageBackends.MEMORY,
        },
        files=FileManifest(
            primary=[
                "app/entrypoints/scheduler.py",
                "app/components/scheduler",
                ".claude/skills/add-scheduled-job",
                "tests/components/test_scheduler.py",
                "tests/components/test_scheduler_jobs.py",
                "docs/components/scheduler.md",
                "app/components/frontend/dashboard/cards/scheduler_card.py",
                "app/components/frontend/dashboard/modals/scheduler_modal.py",
                "app/components/frontend/dashboard/modals/scheduler_history_section.py",
            ],
            extras={
                # The Overseer page's test: needs the web frontend too.
                AnswerKeys.HTMX: ["tests/web/test_overseer_scheduler.py"],
                # Every file gated by ``scheduler_backend != "memory"``: they
                # render empty on memory, so only a database backend adds them.
                SCHEDULER_PERSISTENCE: [
                    "app/services/scheduler",
                    "app/cli/tasks.py",
                    "app/components/backend/api/scheduler.py",
                    "tests/api/test_scheduler_endpoints.py",
                    "tests/services/test_scheduled_task_manager.py",
                    "tests/services/test_scheduler_task_monitor.py",
                    "tests/services/test_scheduler_execution_log.py",
                    "tests/services/test_scheduler_executions_read.py",
                ],
            },
        ),
    ),
    "database": ComponentSpec(
        readme=ReadmeWiring(
            reach="`make migrate` runs Alembic; models under app/models",
            env_groups=["COMPONENT SETTINGS"],
            setup_notes=["The schema is created by `make migrate`, not on first run"],
        ),
        name="database",
        category=PartCategory.DATA,
        tier=2,
        role="store",
        order=40,
        docs_path="components/database",
        type=ComponentType.INFRASTRUCTURE,
        description="Postgres (self-hosted or Neon serverless) or SQLite + SQLModel ORM",
        long_description=(
            "Persistent storage with the SQLModel ORM, Alembic migrations, "
            "and connection pooling. SQLite gives you a zero-config file "
            "database for development; PostgreSQL is the production path. "
            "Most services build on this."
        ),
        # <0.0.45: that release rejects naive datetimes, and every timestamp
        # this template writes is naive UTC (see app/core/time.py).
        pyproject_deps=["sqlmodel>=0.0.14,<0.0.45", "sqlalchemy>=2.0.0,<3"],
        # Note: async driver (aiosqlite or asyncpg) selected based on database_type in copier.yml
        template_files=["app/core/db.py"],
        marker_path="app/core/db.py",
        docker_services=["postgres"],
        # Query's saved queries and the storage catalog, in its own tables
        # (app/components/database), the audit log in its own schema, and
        # the outside systems read into the twin.
        migrations=DATABASE_MIGRATIONS,
        files=FileManifest(
            primary=[
                "app/core/db.py",
                # Seeding a new table's rows (``seeded_on_create``).
                "app/core/seed.py",
                # Tables that keep their deleted rows, and reading them.
                "app/core/soft_deletes.py",
                "tests/core/test_soft_deletes.py",
                "app/components/database",
                "app/cli/storage_cli.py",
                "tests/cli/test_storage_cli.py",
                "tests/core/test_missing_objects.py",
                "tests/components/test_database_saved.py",
                "tests/components/test_database_stored.py",
                "tests/components/test_audit_log.py",
                "app/cli/audit_cli.py",
                "tests/cli/test_audit_cli.py",
                "tests/components/test_schema_gaps.py",
                "app/core/db_activity.py",
                "tests/core/test_db_activity.py",
                # The outside systems the twin reads: kept in a table.
                *OUTSIDE_READ_FILES,
                "tests/core/test_ontology_outside.py",
                "app/services/system/outside_figures.py",
                "tests/services/test_system_aggregates.py",
                "app/services/system/db_transactions.py",
                "tests/services/test_db_transactions.py",
                "app/services/system/db_activity_search.py",
                "tests/_db_activity.py",
                "app/services/system/db_rows.py",
                "tests/services/test_db_rows.py",
                "app/services/system/db_query.py",
                "tests/services/test_db_query.py",
                "tests/services/test_query_tool.py",
                "app/services/system/db_filters.py",
                "tests/services/test_db_filters.py",
                "app/services/system/db_trend.py",
                "tests/services/test_db_trend.py",
                "tests/services/_db_fixtures.py",
                "app/components/backend/api/database.py",
                "tests/api/test_database_endpoints.py",
                "tests/components/frontend/test_database_activity_tab.py",
                "app/components/frontend/dashboard/cards/database_card.py",
                "app/components/frontend/dashboard/modals/database_modal",
                # queryspy only means anything with a database, and the
                # test job runs the gate against this file.
                ".queryspy-baseline.json",
                # The one way a test hands the app's session openers its own.
                "tests/_session.py",
                # The tests of a thing's routes, and their own.
                "tests/_crud.py",
                "tests/test_crud.py",
                # Those of a service that takes a session, and their own.
                "tests/_services.py",
                "tests/test_services.py",
            ],
            extras={
                # The Overseer page's test: needs the web frontend too.
                AnswerKeys.HTMX: [
                    "tests/web/test_overseer_database.py",
                    "tests/web/test_overseer_database_browser.py",
                    "tests/web/test_overseer_database_activity.py",
                    "tests/web/database_page.py",
                    "app/components/web_frontend/routes/partials/overseer_database.py",
                ],
                # Listed under both, so it goes when either does.
                AnswerKeys.SCHEDULER: OUTSIDE_READ_FILES,
            },
        ),
    ),
    "redis": ComponentSpec(
        readme=ReadmeWiring(
            reach="redis:6379 in the compose network; REDIS_URL from the host",
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="redis",
        docs_path="components/redis",
        category=PartCategory.DATA,
        health_name="cache",
        tier=2,
        page="redis",
        role="store",
        order=70,
        type=ComponentType.INFRASTRUCTURE,
        description="Redis for caching, sessions, pub/sub",
        long_description=(
            "In-memory data store used as a cache and message broker. "
            "Powers background job queues and pub/sub messaging between "
            "your services, and gives request handlers a fast shared cache."
        ),
        docker_services=["redis"],
        pyproject_deps=["redis==5.0.8"],
        # Redis ships no app/components/redis directory (it's docker config +
        # dashboard widgets), so its always-generated card is the marker.
        marker_path="app/components/frontend/dashboard/cards/redis_card.py",
        files=FileManifest(
            primary=[
                "app/components/frontend/dashboard/cards/redis_card.py",
                "app/components/frontend/dashboard/modals/redis_modal",
            ],
            extras={
                # The Overseer page's test: needs the web frontend too.
                AnswerKeys.HTMX: ["tests/web/test_overseer_redis.py"],
            },
        ),
    ),
    "storage": ComponentSpec(
        readme=ReadmeWiring(
            mention="object storage",
            reach="app/core/storage.py; local disk or S3 by backend",
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="storage",
        category=PartCategory.DATA,
        tier=2,
        role="bucket",
        order=80,
        docs_path="components/storage",
        type=ComponentType.INFRASTRUCTURE,
        description="S3 object storage for the files an app keeps, SeaweedFS in dev",
        long_description=(
            "An S3 backend for the object store every stack already has: "
            "documents, chat attachments, anything addressed by its content "
            "hash. Talks to any S3-compatible endpoint; the dev stack ships "
            "SeaweedFS in a container. Switching from the filesystem is a "
            "byte copy, never a migration."
        ),
        docker_services=["seaweedfs"],
        pyproject_deps=["boto3>=1.35,<2"],
        marker_path="app/components/storage",
        files=FileManifest(
            primary=[
                "app/components/storage",
                "app/components/frontend/dashboard/cards/storage_card.py",
                "app/components/frontend/dashboard/modals/storage_modal.py",
                "tests/components/test_storage_s3.py",
                "tests/services/test_storage_tool.py",
            ],
        ),
    ),
    "ingress": ComponentSpec(
        readme=ReadmeWiring(
            mention="a reverse proxy",
            reach="Traefik in front of the app; routes from docker-compose labels",
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="ingress",
        category=PartCategory.COMPUTE,
        tier=0,
        depends_on=["backend"],
        order=90,
        docs_path="components/ingress",
        type=ComponentType.INFRASTRUCTURE,
        description="Traefik v3 reverse proxy with TLS",
        long_description=(
            "Reverse proxy and traffic routing with Traefik: automatic "
            "service discovery, admin endpoint protection, and optional "
            "TLS via Let's Encrypt. The front door for deployments."
        ),
        docker_services=["traefik"],
        recommended_components=["backend"],
        marker_path="traefik",
        files=FileManifest(
            primary=[
                "traefik",
                "app/components/frontend/dashboard/cards/ingress_card.py",
                "app/components/frontend/dashboard/modals/ingress_modal.py",
            ],
        ),
    ),
    "observability": ComponentSpec(
        readme=ReadmeWiring(
            mention="observability",
            reach="Logfire tracing; `make logs` for the raw stream",
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="observability",
        category=PartCategory.PLATFORM,
        order=100,
        docs_path="components/observability",
        type=ComponentType.INFRASTRUCTURE,
        description="Pydantic Logfire tracing + metrics + logging",
        long_description=(
            "Distributed tracing, metrics, and log correlation with "
            "Pydantic Logfire. Auto-instruments your application and "
            "adapts to whichever components you enable, so you can see "
            "what production is actually doing."
        ),
        pyproject_deps=["logfire[fastapi,httpx]<6"],
        template_files=["app/components/backend/middleware/logfire_tracing.py"],
        marker_path="app/components/backend/middleware/logfire_tracing.py",
        files=FileManifest(
            primary=[
                "app/components/backend/middleware/logfire_tracing.py",
                "app/components/frontend/dashboard/cards/observability_card.py",
                "app/components/frontend/dashboard/modals/observability_modal",
                "tests/components/test_observability_query.py",
                "tests/components/test_logfire_identity.py",
            ],
        ),
    ),
    "htmx": ComponentSpec(
        readme=ReadmeWiring(
            mention="a web frontend",
            reach="Server-rendered pages at /",
        ),
        name="htmx",
        title="Web Frontend",
        category=PartCategory.APP,
        health_name="web_frontend",
        order=20,
        docs_path="components/web-frontend",
        type=ComponentType.FRONTEND,
        description="Server-rendered pages at `/`: Jinja2 + htmx + Alpine, Tailwind/DaisyUI styling",
        long_description=(
            "Server-rendered pages with Jinja2, htmx, and Alpine.js, styled "
            "with Tailwind and DaisyUI, served at / by the existing "
            "webserver alongside the Flet dashboard at /dashboard. Ships a "
            "generic landing page ready to grow into your own pages."
        ),
        pyproject_deps=["jinja2>=3.1.0,<4"],
        # Overseer's container stats, logs and disk read Docker through
        # deploy's socket proxy; without it those pages stay empty.
        required_components=[ComponentNames.DEPLOY],
        # The htmx tree renders under app/components/web_frontend; the
        # directory is the on-disk marker. Docker watcher services and
        # docs_path land with the asset pipeline and the docs page.
        marker_path="app/components/web_frontend",
        files=FileManifest(
            # The whole tree, its test module, and the node-side build
            # files. Nothing else: app/components/frontend is the CORE Flet
            # frontend and is never gated.
            primary=[
                "app/components/web_frontend",
                "tests/components/test_web_frontend.py",
                "tests/web",
                "tests/js",
                # The Tailwind/DaisyUI pipeline. Non-.jinja assets can't be
                # body-gated, so post-gen cleanup is what keeps them out of
                # projects without the htmx frontend.
                "package.json",
                "tailwind.config.js",
            ],
        ),
    ),
    "inference": ComponentSpec(
        readme=ReadmeWiring(
            mention="local inference",
            reach=(
                "Ollama (OLLAMA_BASE_URL, :11434) or llama.cpp's llama-server "
                "(LLAMACPP_BASE_URL, :8080), on the host or as a compose "
                "service, or Splash (SPLASH_BASE_URL, :8095) on a Mac; "
                "get_inference_engine()"
            ),
            cli_groups=["inference"],
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="inference",
        category=PartCategory.AI,
        tier=2,
        page="inference",
        order=110,
        type=ComponentType.INFRASTRUCTURE,
        description=(
            "Local AI models via Ollama, llama.cpp or Splash, speech via "
            "Kokoro, hearing via speaches, embeddings via llama.cpp"
        ),
        long_description=(
            "Runs language models locally: an Ollama server, or llama.cpp's "
            "llama-server serving one model, on the machine, where a Mac's "
            "GPU is, or as a compose service; or Splash, on Apple silicon "
            "alone. The AI service's local "
            "provider of the same name talks to it, the model catalog lists "
            "what it serves, and the dashboards show its models and "
            "activity. A "
            "speech server can run beside it (Kokoro-FastAPI), which "
            "ai[voice] speaks through, and a hearing server (speaches, "
            "Parakeet on the CPU), which it hears through, and an "
            "embeddings server (llama.cpp holding one embedding model), "
            "which RAG embeds through. With no chat model server "
            "(inference[no_chat]) it runs only those other servers."
        ),
        # The engine's and the speech server's containers only exist for
        # ``placement=docker``; the hearing server's wherever it is chosen.
        # The template generator drops the rest.
        docker_services=[
            *InferenceEngines.CONTAINERS,
            *InferenceSpeech.SERVICES.values(),
            *InferenceHearing.SERVICES.values(),
            *InferenceEmbeddings.SERVICES.values(),
        ],
        options=[
            OptionSpec(
                name="engine",
                mode=OptionMode.SINGLE,
                choices=list(InferenceEngines.CHOICES),
                default=InferenceEngines.DEFAULT,
                answer_key=AnswerKeys.INFERENCE_ENGINE,
                switchable=True,
            ),
            OptionSpec(
                name="placement",
                mode=OptionMode.SINGLE,
                choices=list(InferencePlacement.ALL),
                default=InferencePlacement.DEFAULT,
                answer_key=AnswerKeys.INFERENCE_PLACEMENT,
                about="guided.choice.inference",
            ),
            OptionSpec(
                name="speech",
                mode=OptionMode.SINGLE,
                choices=list(InferenceSpeech.ALL),
                default=InferenceSpeech.DEFAULT,
                answer_key=AnswerKeys.INFERENCE_SPEECH,
                about="guided.choice.inference_speech",
                # No server holds nothing to lose: an installed inference
                # takes one later (``aegis add inference[kokoro_fastapi]``).
                upgrades_from=InferenceSpeech.NONE,
            ),
            OptionSpec(
                name="hearing",
                mode=OptionMode.SINGLE,
                choices=list(InferenceHearing.ALL),
                default=InferenceHearing.DEFAULT,
                answer_key=AnswerKeys.INFERENCE_HEARING,
                about="guided.choice.inference_hearing",
                # As the speech server: ``aegis add inference[speaches]``.
                upgrades_from=InferenceHearing.NONE,
            ),
            OptionSpec(
                name="embeddings",
                mode=OptionMode.SINGLE,
                choices=list(InferenceEmbeddings.ALL),
                default=InferenceEmbeddings.DEFAULT,
                answer_key=AnswerKeys.INFERENCE_EMBEDDINGS,
                about="guided.choice.inference_embeddings",
                # As the others: ``aegis add inference[embeddings]``.
                upgrades_from=InferenceEmbeddings.NONE,
            ),
        ],
        # ``ollama_mode`` mirrors the placement; without the component there
        # is no Ollama, and a later re-add starts from the default.
        reset_answers_on_remove={
            AnswerKeys.OLLAMA_MODE: OllamaMode.NONE,
            AnswerKeys.INFERENCE_PLACEMENT: InferencePlacement.DEFAULT,
            AnswerKeys.INFERENCE_SPEECH: InferenceSpeech.DEFAULT,
            AnswerKeys.INFERENCE_HEARING: InferenceHearing.DEFAULT,
            AnswerKeys.INFERENCE_EMBEDDINGS: InferenceEmbeddings.DEFAULT,
        },
        docs_path="components/inference",
        marker_path="app/components/inference/ollama.py",
        files=FileManifest(
            primary=[
                "app/components/inference",
                "app/components/backend/api/inference.py",
                "app/cli/inference.py",
                "app/services/system/health_inference.py",
                "app/services/system/health_speech.py",
                "app/services/system/health_hearing.py",
                "app/services/system/health_embeddings.py",
                "app/components/frontend/dashboard/cards/inference_card.py",
                "app/components/frontend/dashboard/modals/inference_modal",
                "tests/components/test_inference.py",
                "tests/components/test_inference_engine.py",
                "tests/components/test_inference_library.py",
                "tests/components/test_inference_restart.py",
                "tests/components/test_inference_metrics.py",
                "tests/components/test_inference_overview.py",
                "tests/components/test_ollama_library.py",
                "tests/api/test_inference_endpoints.py",
                "tests/cli/test_inference_cli.py",
                "tests/components/frontend/test_inference_model_table.py",
                "tests/_fake_ollama.py",
                "tests/_fake_llamacpp.py",
                "tests/_fake_splash.py",
                "tests/test_dev_tasks_host_servers.py",
            ],
            extras={
                # The Overseer's Inference page, only where the htmx frontend
                # is.
                AnswerKeys.HTMX: [
                    "app/components/web_frontend/overseer_inference.py",
                    "app/components/web_frontend/overseer_inference_text.py",
                    "app/components/web_frontend/overseer_inference_speech.py",
                    "app/components/web_frontend/overseer_inference_hearing.py",
                    "app/components/web_frontend/overseer_inference_library.py",
                    "app/components/web_frontend/routes/partials/overseer_inference.py",
                    "app/components/web_frontend/templates/pages/overseer/inference",
                    "tests/web/test_overseer_inference.py",
                    "tests/web/test_overseer_inference_hearing.py",
                    "tests/web/test_overseer_inference_library.py",
                ],
            },
        ),
    ),
    "secrets": ComponentSpec(
        readme=ReadmeWiring(
            mention="a secret store",
            reach=(
                "app.core.secrets: await secrets.get(name); Overseer > Secrets; "
                "ENCRYPTION_KEY in .env"
            ),
            cli_groups=["secrets"],
            env_groups=["COMPONENT SETTINGS"],
        ),
        name="secrets",
        category=PartCategory.PLATFORM,
        holds_keys=True,
        docs_path="components/secrets",
        type=ComponentType.INFRASTRUCTURE,
        description="Encrypted credential store: keys set while the app runs, checked with the provider on paste, never shown again",
        long_description=(
            "Makes credentials writable without a restart: keys are stored "
            "encrypted in the database, read live by the webserver, worker and "
            "scheduler, and never shown again after saving (only their last "
            "four characters). A key set in .env still wins. Sits behind "
            "app.core.secrets, which every project has."
        ),
        required_components=["database"],
        options=[
            OptionSpec(
                name="backend",
                mode=OptionMode.SINGLE,
                choices=list(SecretsBackends.ALL),
                default=SecretsBackends.DEFAULT,
                answer_key=AnswerKeys.SECRETS_BACKEND,
            ),
        ],
        migrations=[SECRETS_MIGRATION],
        marker_path="app/components/secrets/store.py",
        files=FileManifest(
            primary=[
                "app/components/secrets",
                "app/components/backend/api/secrets",
                "tests/_secret_store.py",
                "tests/components/test_secrets_store.py",
                "tests/api/test_secrets_endpoints.py",
                "app/components/frontend/dashboard/cards/secrets_card.py",
                "app/components/frontend/dashboard/modals/secrets_modal.py",
                "tests/components/frontend/test_secrets_modal.py",
                "app/cli/secrets_cli.py",
                "tests/cli/test_secrets_cli.py",
            ],
        ),
    ),
    "deploy": ComponentSpec(
        readme=ReadmeWiring(
            mention="a deploy target",
            reach=(
                "`aegis deploy`; the socket-proxy service answers the Overseer's "
                "read-only Docker queries"
            ),
        ),
        name="deploy",
        category=PartCategory.STACK,
        docs_path="components/deploy",
        type=ComponentType.INFRASTRUCTURE,
        description="Deployment target (Docker Compose), read by the Overseer",
        long_description=(
            "Where the app runs, as a component: Docker Compose on a host "
            "today. Adds a socket proxy, the only container that touches the "
            "Docker socket, answering read-only queries (containers, stats, "
            "logs, disk) so the Overseer can show what is running without "
            "the webserver ever holding the socket."
        ),
        docker_services=["socket-proxy"],
        agents=["deploy-agent"],
        page="deployments",
        options=[
            OptionSpec(
                name="target",
                mode=OptionMode.SINGLE,
                choices=list(DeployTargets.ALL),
                default=DeployTargets.DEFAULT,
                answer_key=AnswerKeys.DEPLOY_TARGET,
            ),
        ],
        marker_path="app/components/deploy",
        # Deploy history; generated only with a database, see
        # get_services_needing_migrations().
        migrations=[DEPLOY_MIGRATION],
        files=FileManifest(
            primary=[
                "app/components/deploy",
                "tests/components/test_deploy_runtime.py",
                "tests/components/test_deploy_agent.py",
                "app/components/backend/api/deploy",
                "tests/api/test_deploy_endpoints.py",
            ],
            # Deploy history: only with a database to keep it in. Keyed by
            # the answer that gates it, so ``aegis add`` copies the group
            # exactly when the project has one.
            extras={
                AnswerKeys.DATABASE: [
                    "app/components/deploy/models.py",
                    "app/components/deploy/history.py",
                    "app/components/backend/startup/deploy_history.py",
                    "app/cli/deploy_cli.py",
                    "tests/components/test_deploy_history.py",
                    "tests/_deploy_events.py",
                    *OFFSITE_FILES,
                ],
                # The nightly off-site copy needs the backup the scheduler
                # takes and the database to record it in: listed under both,
                # so it goes when either does.
                AnswerKeys.SCHEDULER: OFFSITE_FILES,
            },
        ),
    ),
    "mcp": ComponentSpec(
        readme=ReadmeWiring(
            mention="an MCP server",
            reach=(
                "`<app> mcp`: the granted tools, over stdio, for Claude "
                "Desktop, Claude Code or a local model"
            ),
        ),
        name="mcp",
        title="MCP",
        category=PartCategory.AI,
        docs_path="components/mcp",
        type=ComponentType.INFRASTRUCTURE,
        description="Serves the app's own tools to Claude Desktop, Claude Code or a local model over MCP: the tools you grant, never a write",
        long_description=(
            "Serves the app's own registered tools to an outside assistant "
            "(Claude Desktop, Claude Code, a local model) over MCP, through "
            "FastMCP. A client sees only the tools granted in MCP_TOOLS, and "
            "never a write; every call is recorded with the client that made it."
        ),
        pyproject_deps=["fastmcp>=3.4.10,<4"],
        marker_path="app/components/mcp",
        # The activity record; generated only with a database, see
        # get_services_needing_migrations().
        migrations=[MCP_MIGRATION],
        files=FileManifest(
            primary=[
                "app/components/mcp",
                "app/cli/mcp_cli.py",
                "app/services/system/ui_mcp.py",
                "app/components/frontend/dashboard/cards/mcp_card.py",
                "app/components/frontend/dashboard/modals/mcp_modal.py",
                "app/components/frontend/dashboard/modals/mcp_tokens.py",
                "tests/components/test_mcp.py",
                "tests/components/mcp_calls.py",
                "tests/components/test_mcp_proposals.py",
                "tests/components/frontend/test_mcp_modal.py",
            ],
            extras={
                # The activity record and tokens: only with a database to
                # keep them in. A token is a person's with auth, the
                # operator's without (``tokens.py``).
                AnswerKeys.DATABASE: [
                    "app/components/mcp/models/__init__.py",
                    "app/components/mcp/models/calls.py",
                    "app/components/mcp/models/clients.py",
                    "app/components/mcp/activity.py",
                    "tests/components/test_mcp_activity.py",
                    "app/components/mcp/models/tokens.py",
                    "app/components/mcp/tokens.py",
                    "app/components/mcp/user_hooks.py",
                    "app/components/mcp/http.py",
                    "app/components/backend/startup/mcp_lifespan.py",
                    "app/components/backend/shutdown/mcp_lifespan.py",
                    "app/components/backend/api/mcp_tokens.py",
                    "app/cli/mcp_tokens_cli.py",
                    "tests/components/test_mcp_tokens.py",
                    "tests/components/test_mcp_http.py",
                    *MCP_SIGN_IN_FILES,
                ],
                # Signing an agent in given the URL alone: someone to sign
                # in, the pages to ask them on, and the database.
                AnswerKeys.AUTH: MCP_SIGN_IN_FILES,
                # run_code: the AI service's code mode, over MCP.
                AnswerKeys.AI: [
                    "app/components/mcp/run_code.py",
                    "tests/components/test_mcp_run_code.py",
                ],
                # The Overseer page, where the htmx frontend is.
                AnswerKeys.HTMX: [
                    "app/components/web_frontend/overseer_mcp.py",
                    "app/components/web_frontend/routes/partials/overseer_mcp.py",
                    "app/components/web_frontend/templates/pages/overseer/mcp",
                    "tests/web/test_overseer_mcp.py",
                    *MCP_SIGN_IN_FILES,
                ],
            },
        ),
    ),
    ComponentNames.BROWSER: ComponentSpec(
        readme=ReadmeWiring(
            mention="a browser",
            reach="browser:3000 in the compose network; BROWSER_URL from the host",
            env_groups=["COMPONENT SETTINGS"],
        ),
        name=ComponentNames.BROWSER,
        category=PartCategory.COMPUTE,
        tier=2,
        order=120,
        docs_path="components/browser",
        type=ComponentType.INFRASTRUCTURE,
        description="Remote Chromium in its own container, driven over Playwright: JavaScript pages, sign-ins, a bot that joins a meeting",
        long_description=(
            "A Chromium the app drives over Playwright's remote protocol, in "
            "its own container: pages that need JavaScript, sign-ins, a bot "
            "that joins a meeting. The app ships only the Playwright client; "
            "the browser and its system libraries stay in the container."
        ),
        docker_services=[ComponentNames.BROWSER],
        # Must match the browser image; tests/core/test_browser_component.py checks.
        pyproject_deps=["playwright==1.63.0"],
        marker_path="app/components/browser",
        files=FileManifest(
            primary=[
                "app/components/browser",
                "app/components/frontend/dashboard/cards/browser_card.py",
                "app/components/frontend/dashboard/modals/browser_modal.py",
                "tests/components/test_browser.py",
                "tests/components/frontend/test_browser_modal.py",
                "tests/_browser.py",
            ],
            extras={AnswerKeys.HTMX: ["tests/web/test_overseer_browser.py"]},
        ),
    ),
    ComponentNames.RUNNER: ComponentSpec(
        readme=ReadmeWiring(
            mention="a runner",
            reach="/api/v1/runner and the `runner` CLI; Overseer > Runner",
            cli_groups=["runner"],
        ),
        name=ComponentNames.RUNNER,
        category=PartCategory.AI,
        docs_path="components/runner",
        type=ComponentType.INFRASTRUCTURE,
        description="Work the app sends out to a coding agent: a queue of runs, and a runner on any machine with the repository that answers them",
        long_description=(
            "A queue of work the app asks of a coding agent, and the runner "
            "that answers it: a process on any machine with the repository "
            "and the agent's login, which claims a run over the API with a "
            "token of its own, runs a headless command for it in a fresh "
            "worktree, and posts back what it printed. Meetings asks its "
            "questions of it; any service can."
        ),
        required_components=[ComponentNames.BACKEND, ComponentNames.DATABASE],
        # Its dev service: on the runner's Overseer page and in its logs.
        agents=["runner"],
        migrations=[RUNNER_MIGRATION],
        marker_path="app/components/runner",
        files=FileManifest(
            primary=[
                "app/components/runner",
                "app/components/backend/api/runner.py",
                "app/components/backend/startup/runner_recovery.py",
                "app/components/backend/shutdown/runner_recovery.py",
                "app/cli/runner.py",
                "scripts/runner_folders.py",
                "app/components/frontend/dashboard/cards/runner_card.py",
                "app/components/frontend/dashboard/modals/runner_modal.py",
                "tests/_runner.py",
                "tests/test_runner_folders.py",
                "tests/components/test_runner.py",
                "tests/components/test_runner_worktrees.py",
                "tests/components/test_runner_push.py",
                "tests/components/test_runner_runs.py",
                "tests/components/test_runner_tokens.py",
                "tests/components/test_runner_hooks.py",
                "tests/components/test_runner_health.py",
                "tests/components/frontend/test_runner_modal.py",
                "tests/api/test_runner_endpoints.py",
            ],
            # The Overseer page, where the htmx frontend is.
            extras={
                AnswerKeys.HTMX: [
                    "app/components/web_frontend/overseer_runner.py",
                    "app/components/web_frontend/routes/partials/overseer_runner.py",
                    "app/components/web_frontend/templates/pages/overseer/runner",
                    "app/components/web_frontend/static/marks/claude-code.svg",
                    "tests/web/test_overseer_runner.py",
                ],
            },
        ),
    ),
}
