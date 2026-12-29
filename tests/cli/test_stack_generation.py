"""
Stack Generation Matrix Tests for Aegis Stack CLI.

This module tests all valid component combinations to ensure every possible
stack configuration generates successfully and produces valid project structures.

Test Matrix:
1. base                       (backend + frontend only)
2. base + scheduler           (APScheduler component)
3. base + worker              (Redis + arq workers; covers redis component transitively)
4. base + worker + scheduler  (full processing stack)
5. service rows (auth_basic, auth_org, ai_service, insights, payment, blog, comms)
   each pair the service with the components it needs (database, scheduler,
   etc.), so the database component is exercised through the service rows
   rather than as its own row.
6. everything                 (kitchen sink)

Each combination must:
- Generate without errors
- Create correct file structure
- Include proper dependencies
- Generate valid Docker configuration
- Pass basic validation checks
"""

from typing import Any

import pytest

from .test_utils import (
    validate_docker_compose,
    validate_project_structure,
    validate_pyproject_dependencies,
)

# Slow: this file runs in CI's own ``generation`` jobs (sharded, in parallel
# with ``test``) and locally as ``make test-stacks``. In the fast lane too it
# ran twice per PR and, pinned to one xdist worker, set the length of
# ``test`` (#1355).
pytestmark = [pytest.mark.slow, pytest.mark.xdist_group("generated_stacks")]


class StackCombination:
    """Represents a stack component combination for testing."""

    def __init__(
        self,
        name: str,
        components: list[str],
        description: str,
        expected_files: list[str],
        expected_docker_services: list[str],
        expected_pyproject_deps: list[str],
        services: list[str] | None = None,
    ):
        self.name = name
        self.components = components
        self.services = services or []
        self.description = description
        self.expected_files = expected_files
        self.expected_docker_services = expected_docker_services
        self.expected_pyproject_deps = expected_pyproject_deps

    @property
    def components_str(self) -> str:
        """Get components as comma-separated string for CLI."""
        return ",".join(self.components) if self.components else ""

    @property
    def project_name(self) -> str:
        """Get project name for this combination."""
        return f"test-{self.name}"

    @property
    def project_slug(self) -> str:
        """Get installed-script slug (``aegis init`` hyphenates underscores).

        Combinations named with underscores (``auth_basic``, ``ai_service``)
        produce ``test-auth_basic`` as a raw name, but the generated project's
        ``[project.scripts]`` entry — and therefore the ``uv run <name>`` CLI
        invocation — uses the hyphenated form (``test-auth-basic``). Tests
        that spawn the installed script must use this property; tests that
        refer to the raw name (e.g. as an ``aegis init`` argument) use
        ``project_name``.
        """
        return self.project_name.replace("_", "-")


# Define all valid stack combinations
STACK_COMBINATIONS = [
    StackCombination(
        name="base",
        components=[],
        description="Base stack with backend and frontend only",
        expected_files=[
            "app/components/backend/",
            "app/components/frontend/",
            "app/entrypoints/webserver.py",
            "docker-compose.yml",
            "pyproject.toml",
            "Makefile",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "uvicorn"],
    ),
    # ``redis`` stack dropped from the matrix — ``worker`` and ``full`` both
    # pull redis transitively, so a redis-only row added no unique coverage.
    # The ``base_with_redis`` cache entry in conftest.py is still used by
    # tests/cli/test_add_worker.py, so it stays.
    StackCombination(
        name="scheduler",
        components=["scheduler"],
        description="Base stack with scheduler (APScheduler only, no Redis)",
        expected_files=[
            "app/components/backend/",
            "app/components/frontend/",
            "app/components/scheduler/",
            "app/entrypoints/webserver.py",
            "app/entrypoints/scheduler.py",
            "docker-compose.yml",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "apscheduler"],
    ),
    StackCombination(
        name="storage",
        components=["storage"],
        description="Base stack with the S3 object store (SeaweedFS in dev)",
        expected_files=[
            "app/components/backend/",
            "app/components/frontend/",
            "app/components/storage/s3.py",
            "app/components/frontend/dashboard/cards/storage_card.py",
            "app/components/frontend/dashboard/modals/storage_modal.py",
            "tests/components/test_storage_s3.py",
            "docker-compose.yml",
        ],
        expected_docker_services=["webserver", "seaweedfs"],
        expected_pyproject_deps=["fastapi", "flet", "boto3"],
    ),
    StackCombination(
        name="browser",
        components=["browser"],
        description="Base stack with a remote-driven browser (Playwright server)",
        expected_files=[
            "app/components/backend/",
            "app/components/browser/client.py",
            "app/components/browser/settings.py",
            "app/components/browser/health.py",
            "tests/components/test_browser.py",
            "docker-compose.yml",
        ],
        expected_docker_services=["webserver", "browser"],
        expected_pyproject_deps=["fastapi", "flet", "playwright"],
    ),
    StackCombination(
        name="runner",
        # Without meetings: any service can ask a run of a coding agent.
        components=["runner"],
        description="Base stack with the runner (work sent out to a coding agent)",
        expected_files=[
            "app/components/runner/runs.py",
            "app/components/runner/client.py",
            "app/components/backend/api/runner.py",
            "app/cli/runner.py",
            "app/components/frontend/dashboard/cards/runner_card.py",
            "app/components/frontend/dashboard/modals/runner_modal.py",
            "tests/components/test_runner.py",
            "alembic/versions/001_runner.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel", "alembic"],
    ),
    StackCombination(
        name="documents_worker",
        components=["worker", "database"],
        services=["documents"],
        description="Documents with a worker: extraction runs on the queue",
        expected_files=[
            "app/components/worker/",
            "app/services/documents/domains/extraction/dispatch.py",
            "app/services/documents/domains/extraction/jobs.py",
            "app/components/worker/tasks/document_tasks.py",
            "alembic/versions/001_documents.py",
            "docker-compose.yml",
        ],
        expected_docker_services=["webserver", "redis", "worker-system"],
        expected_pyproject_deps=["fastapi", "flet", "arq", "pypdfium2"],
    ),
    StackCombination(
        name="worker",
        components=["worker"],
        description="Base stack with worker queues (includes Redis)",
        expected_files=[
            "app/components/backend/",
            "app/components/frontend/",
            "app/components/worker/",
            "app/entrypoints/webserver.py",
            "docker-compose.yml",
        ],
        expected_docker_services=[
            "webserver",
            "redis",
            "worker-system",
            "worker-load-test",
        ],
        expected_pyproject_deps=["fastapi", "flet", "arq", "redis"],
    ),
    StackCombination(
        name="full",
        components=["worker", "scheduler"],
        description="Full processing stack with both worker and scheduler",
        expected_files=[
            "app/components/backend/",
            "app/components/frontend/",
            "app/components/worker/",
            "app/components/scheduler/",
            "app/entrypoints/webserver.py",
            "app/entrypoints/scheduler.py",
            "docker-compose.yml",
        ],
        expected_docker_services=[
            "webserver",
            "redis",
            "scheduler",
            "worker-system",
            "worker-load-test",
        ],
        expected_pyproject_deps=["fastapi", "flet", "arq", "apscheduler", "redis"],
    ),
    # ``database`` stack dropped from the matrix — every service-with-database
    # row (auth_org, ai_service, insights, payment, blog) already exercises the
    # database component end-to-end. The ``base_with_database`` cache entry
    # in conftest.py is still used by 6 other test files, so it stays.
    #
    # NOTE: the matrix build step runs each generated project's ``make check``,
    # and postgres-engine projects (plain ``database[postgres]`` or
    # ``database[neon]``) cannot run their full test suite without a live
    # database server — app-startup/health tests connect to postgres, which is
    # not running in CI. That is why every matrix row uses the sqlite engine.
    # Neon generation/config/compose is covered by ``TestNeonConfiguration`` in
    # tests/cli/test_database_config.py; lint+typecheck of the generated Neon
    # code is verified separately (it needs no database).
    StackCombination(
        name="auth_basic",
        components=[],
        services=["auth"],
        description="Auth service only (smallest auth slice)",
        expected_files=[
            "app/services/auth/",
            "app/components/backend/api/auth/",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet"],
    ),
    StackCombination(
        name="auth_org",
        # Carries `oauth` too: the provider flow, its own user-service path
        # and its test file are all gated behind that flag, and nothing in
        # the matrix set it - so a generated oauth stack shipped a lint
        # failure (N818) that no job could see.
        components=["database"],
        services=["auth[org,oauth]"],
        description="Auth at org/RBAC level with OAuth + database",
        expected_files=[
            "app/services/auth/",
            "app/core/db.py",
            "app/models/org.py",
            "app/services/auth/domains/orgs/organizations.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel"],
    ),
    StackCombination(
        name="ai_service",
        # Carries `rag` as well: it is a whole service (its own API, CLI,
        # tests and dashboard tab) gated behind one flag, and nothing in
        # the matrix set that flag, so none of it was ever generated. Folded
        # in here rather than given a row, which costs no extra runner.
        # ``embed_in_process`` is named so the flag is built somewhere: this
        # stack's default is the same.
        components=["database"],
        services=["ai[sqlite,rag,embed_in_process]"],
        description="AI service with sqlite backend + RAG + database",
        expected_files=[
            "app/services/ai/",
            "app/services/rag/",
            "app/components/backend/api/rag/",
            "app/cli/rag/",
            "app/core/db.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="ai_ollama",
        # ``ai[ollama]`` pulls in the inference component, on the host by
        # default, which needs no running Ollama to import and render. Without
        # the component post-gen strips the whole Ollama surface, including
        # ``tests/components/frontend/test_inference_model_table.py``.
        # Carries ``rag`` too: with Ollama in the stack it embeds there, so
        # this is the row that generates RAG without torch (``ai_service``
        # is the one with the in-process embedder).
        components=["database"],
        services=["ai[ollama,sqlite,rag,embed_server]"],
        description="AI on local Ollama: the provider pulls in inference, RAG embeds there",
        expected_files=[
            "app/services/rag/embedders.py",
            "app/components/frontend/dashboard/modals/inference_modal/",
            "app/components/frontend/dashboard/cards/inference_card.py",
            "app/components/inference/ollama.py",
            "tests/components/test_inference.py",
            "app/services/system/health_inference.py",
            "tests/components/frontend/test_inference_model_table.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="inference_docker",
        # The component on its own, no AI service: the Ollama client, health
        # check and dashboard stand alone, and the container ships.
        components=["inference[docker]"],
        services=[],
        description="Inference in docker without the AI service",
        expected_files=[
            "app/components/inference/ollama.py",
            "app/components/inference/activity.py",
            "app/services/system/health_inference.py",
            "tests/components/test_inference.py",
        ],
        expected_docker_services=["webserver", "ollama"],
        expected_pyproject_deps=["fastapi", "flet"],
    ),
    StackCombination(
        name="inference_llamacpp",
        # The second engine in docker, with the AI provider that chats with
        # it: llama-server's container in place of Ollama's. And a second
        # llama-server that embeds for RAG, so the app holds no model.
        components=["inference[llamacpp,docker,embeddings]"],
        services=["ai[pydantic-ai,sqlite,llamacpp,rag]"],
        description="llama.cpp in docker with the llamacpp provider",
        expected_files=[
            "app/components/inference/llamacpp.py",
            "tests/_fake_llamacpp.py",
            "app/services/system/health_inference.py",
            "app/services/rag/embedders.py",
        ],
        expected_docker_services=["webserver", "llamacpp", "embeddings"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="inference_splash",
        # The third engine, with the AI provider that chats with it: on
        # the host alone (it runs on Metal), so no container ships.
        components=["inference[splash]"],
        services=["ai[pydantic-ai,sqlite,splash]"],
        description="Splash on the host with the splash provider",
        expected_files=[
            "app/components/inference/splash.py",
            "tests/_fake_splash.py",
            "app/services/system/health_inference.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="inference_no_chat",
        # No chat model server: a hosted provider chats, and the component
        # runs only its embeddings server, which RAG embeds through.
        components=["inference[no_chat,embeddings]"],
        services=["ai[pydantic-ai,sqlite,anthropic,rag]"],
        description="The embeddings server alone, beside a hosted provider",
        expected_files=[
            "app/components/inference/engine.py",
            "app/services/system/health_inference.py",
            "app/services/rag/embedders.py",
        ],
        expected_docker_services=["webserver", "embeddings"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="inference_speech",
        # A speech and a hearing server beside Ollama, all in docker: their
        # containers, the speech server's health under the inference check,
        # and its Overseer page.
        components=["htmx", "inference[docker,kokoro_fastapi,speaches]"],
        services=[],
        description="Inference in docker with speech and hearing servers",
        expected_files=[
            "app/core/speech_server.py",
            "app/services/system/health_speech.py",
            "app/components/web_frontend/templates/pages/overseer/inference/_speech_overview.html",
            "tests/core/test_speech_server.py",
            "app/services/system/health_hearing.py",
            "app/services/system/health_embeddings.py",
            "app/components/web_frontend/overseer_inference_hearing.py",
            "app/components/web_frontend/templates/pages/overseer/inference/_hearing_overview.html",
        ],
        expected_docker_services=["webserver", "ollama", "kokoro-fastapi", "speaches"],
        expected_pyproject_deps=["fastapi", "flet"],
    ),
    StackCombination(
        name="deploy",
        # The compose target on its own: the socket proxy and the docker
        # runtime backend the Overseer reads through it.
        components=["deploy"],
        services=[],
        description="Deploy component, compose target (socket proxy)",
        expected_files=[
            "app/components/deploy/__init__.py",
        ],
        expected_docker_services=["webserver", "socket-proxy"],
        expected_pyproject_deps=["fastapi", "flet"],
    ),
    StackCombination(
        name="mcp_finance",
        # MCP over stdio serving finance's read tools, without the AI
        # service: the registry is core, so the tools need no agent.
        components=["database", "scheduler", "mcp"],
        services=["finance"],
        description="MCP component serving finance tools, no AI service",
        expected_files=[
            "app/components/mcp/__init__.py",
            "app/components/mcp/server.py",
            "app/cli/mcp_cli.py",
            "app/components/mcp/activity.py",
            "tests/components/test_mcp.py",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "fastmcp"],
    ),
    StackCombination(
        name="ai_langchain",
        # finance too: its analyst is the AI service's main framework-
        # specific consumer, and its langchain branch was never built.
        # Voice and htmx: live calls are Pydantic AI's, and their files once
        # shipped here too, where ``pydantic_ai`` is not installed.
        components=["database", "scheduler", "htmx"],
        services=["ai[sqlite,langchain,openai,voice]", "finance"],
        description="AI service on the LangChain framework + finance, voice, htmx",
        expected_files=[
            "app/services/ai/",
            "app/services/finance/",
            "tests/services/ai/test_langchain_turns.py",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "langchain-openai"],
    ),
    StackCombination(
        name="ai_voice",
        components=[],
        services=["ai[voice]"],
        description="Voice with no database: usage recording has nowhere to write",
        expected_files=[
            "app/services/ai/domains/voice/stt/service.py",
            "app/services/ai/domains/voice/tts/service.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    StackCombination(
        name="ai_evals",
        components=["database"],
        services=["ai[sqlite,evals]"],
        description="The eval harness: its starter dataset plays in the project's tests",
        expected_files=[
            "app/services/ai/domains/evals/runner.py",
            "evals/starter.yaml",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "pydantic-ai"],
    ),
    # Dramatiq registers its system tasks its own way, and with no scheduler
    # the worker binds no job tasks: no other stack has either.
    StackCombination(
        name="ai_evals_dramatiq",
        components=["worker[dramatiq]", "database"],
        services=["ai[sqlite,evals]"],
        description="Evals on a dramatiq worker, with no scheduler",
        expected_files=["app/components/worker/queues/system.py"],
        expected_docker_services=["webserver", "redis", "worker-system"],
        expected_pyproject_deps=["fastapi", "dramatiq", "pydantic-ai"],
    ),
    StackCombination(
        name="insights",
        # Every source, not the default two: `plausible` and `reddit` have
        # collectors of their own that nothing generated.
        components=["database", "scheduler", "htmx"],
        services=["insights[github,pypi,plausible,reddit]"],
        description="Insights service, all four sources + database + scheduler",
        expected_files=[
            "app/services/insights/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "apscheduler"],
    ),
    StackCombination(
        name="insights_per_user",
        components=["database", "scheduler"],
        services=["auth[org]", "insights[per_user]"],
        description="Per-user insights: auth[org] + Project model + project_id FKs",
        expected_files=[
            "app/services/insights/",
            "app/services/insights/domains/projects.py",
            "app/services/auth/",
            "app/core/db.py",
            "app/core/encryption.py",
            "app/core/github.py",
            "app/components/scheduler/",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "apscheduler"],
    ),
    StackCombination(
        name="payment",
        components=["database", "htmx"],
        services=["payment"],
        description="Payment service (Stripe) + database",
        expected_files=[
            "app/services/payment/",
            "app/core/db.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "stripe"],
    ),
    StackCombination(
        name="blog",
        components=["database", "htmx"],
        services=["blog"],
        description="Blog service + database",
        expected_files=[
            "app/services/blog/",
            "app/components/backend/api/blog/",
            "app/core/db.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel"],
    ),
    StackCombination(
        name="research",
        # The service on its own: no auth (every watch unowned) and no
        # scheduler (a watch refreshes when asked). ``everything`` carries it
        # with every other service.
        components=["database", "htmx"],
        services=["research"],
        description="Research service (watches, outside items) + database",
        expected_files=[
            "app/services/research/",
            "app/components/backend/api/research/",
            "app/cli/research.py",
            "app/core/db.py",
            "alembic/versions/001_research.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel", "alembic"],
    ),
    StackCombination(
        name="tracker",
        # No auth: read with the pasted token. ``everything`` carries it with
        # sign-in, a scheduler and a worker.
        components=["database", "htmx"],
        services=["tracker[github]"],
        description="Tracker service (sources, milestones, items) + database",
        expected_files=[
            "app/services/tracker/",
            "app/core/github.py",
            "app/components/backend/api/tracker/",
            "app/cli/tracker.py",
            "app/cli/changes_cli.py",
            "alembic/versions/001_tracker.py",
            "alembic/versions/002_change_queue.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel", "alembic"],
    ),
    StackCombination(
        name="meetings",
        # The service on its own: no auth (every meeting unowned). It brings
        # the browser component the bot joins through.
        components=["database", "htmx", "browser", "runner"],
        services=["meetings"],
        description="Meetings service (calls, participants, transcript) + database",
        expected_files=[
            "app/services/meetings/",
            "app/cli/meetings.py",
            "app/components/browser/client.py",
            "app/components/runner/runs.py",
            "app/components/web_frontend/overseer_runner.py",
            "app/core/db.py",
            "alembic/versions/001_meetings.py",
        ],
        expected_docker_services=["webserver", "browser"],
        expected_pyproject_deps=[
            "fastapi",
            "flet",
            "sqlmodel",
            "alembic",
            "playwright",
        ],
    ),
    StackCombination(
        name="documents_auth",
        # Paired with auth deliberately: the documents routes sit behind
        # ``get_current_active_user`` whenever the auth service is present,
        # and the generated suite 401'd on every request in that shape while
        # the matrix stayed green (#1179). ``documents_worker`` below is the
        # same service WITHOUT auth, so both shapes stay covered and this
        # costs no extra runner. ``ai[pydantic-ai]`` too: naming no backend
        # it takes memory, which has no active-model or usage tables, and the
        # vision reader imported them anyway, so every documents + ai stack
        # on it failed at import (#1823) with no row generating one.
        components=["database", "htmx"],
        services=["auth", "documents", "ai[pydantic-ai]"],
        description="Document store + auth (owner-scoped) + ai (memory) + database",
        expected_files=[
            "app/services/auth/",
            "app/services/documents/",
            "app/components/backend/api/documents/",
            "app/core/storage.py",
            "app/core/db.py",
            # 002, not 001: auth's migration takes the first slot in this
            # stack. The number moves with whatever else the row carries,
            # which is why no other row pins one.
            "alembic/versions/002_documents.py",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel", "alembic"],
    ),
    StackCombination(
        name="finance",
        # Finance requires database + scheduler; auth is optional (owner FK
        # via finance_auth_link when present). This row proves standalone.
        components=["database", "scheduler"],
        services=["finance"],
        description="Finance service + database + scheduler (standalone)",
        expected_files=[
            "app/services/finance/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel"],
    ),
    StackCombination(
        name="finance_auth",
        # The owner-scoped half of finance. With auth present the finance
        # router's ``get_owner_user_id`` resolves through
        # ``get_current_active_user``, so every route both authenticates and
        # filters rows by owner — a path the standalone ``finance`` row above
        # (owner is always ``None``) cannot reach. This row exists because the
        # generated finance endpoint tests once 401'd in every auth stack
        # while the matrix stayed green.
        components=["database", "scheduler"],
        services=["auth", "finance"],
        description="Finance service + auth (owner-scoped) + database + scheduler",
        expected_files=[
            "app/services/finance/",
            "app/services/auth/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel"],
    ),
    StackCombination(
        name="finance_ai_rbac",
        # Finance's two neighbours, which nothing else in the matrix pairs
        # it with. AI is what renders ``api/finance/analyst.py`` at all
        # (it needs a non-memory backend and pydantic-ai), so without it
        # the finance clock guard walks a directory the file is missing
        # from. RBAC is what puts the NOT NULL ``role`` column on ``user``,
        # which the finance sentinel owner row has to name. One bug each,
        # both invisible to every other row.
        #
        # ``rbac`` rather than ``org``: role is the whole point and org
        # only adds tables and tests on top, and this suite has to finish
        # inside QUALITY_CHECK_TIMEOUTS["tests"] — the kitchen sink is
        # already near it, which is why finance is not simply added there.
        components=["database", "scheduler", "htmx"],
        # htmx too: finance and AI's Overseer pages together, the shape
        # that shipped three bugs no row built. The other services take
        # htmx on their own rows; ``everything`` cannot carry it in time.
        # Guest sign-in too: its login page and its chat mount for guests
        # need htmx and a pydantic-ai chat on a database, which only this row
        # has beside auth.
        services=["auth[rbac,guest]", "ai[sqlite]", "finance"],
        description="Finance beside AI and RBAC auth: analyst renders, user.role exists",
        expected_files=[
            "app/services/finance/",
            "app/components/backend/api/finance/analyst.py",
            "tests/services/test_finance_clock.py",
            "app/core/db.py",
            "app/components/web_frontend/guest_chat.py",
            "tests/web/test_guest_login.py",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel", "pydantic-ai"],
    ),
    StackCombination(
        name="comms",
        components=["htmx"],
        services=["comms"],
        description="Communications service (Twilio/SendGrid) only",
        expected_files=[
            "app/services/comms/",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet"],
    ),
    # htmx rows. Every one asserts BOTH frontends and BOTH of their deps: the
    # htmx frontend is additive, so a stack that ships it and loses the Flet
    # dashboard is the failure these rows exist to catch.
    StackCombination(
        name="base_htmx",
        components=["htmx"],
        # The AI service on its memory backend: no database, so the
        # Overseer's AI pages must load without one (the only row that has
        # htmx and AI but no persistence).
        services=["ai"],
        description="htmx web frontend alongside the core Flet dashboard",
        expected_files=[
            "app/components/web_frontend/overseer_ai_agents.py",
            "app/components/web_frontend/main.py",
            "app/components/web_frontend/templates/pages/landing.html",
            "app/components/frontend/main.py",
            "package.json",
            "tailwind.config.js",
            "app/components/deploy/",
        ],
        expected_docker_services=["webserver", "socket-proxy"],
        expected_pyproject_deps=["fastapi", "flet", "jinja2"],
    ),
    StackCombination(
        name="htmx_auth",
        # Inference rides along: its Overseer page needs the htmx frontend and
        # auth's Overseer, and it renders here without the AI service. So
        # does the secrets component: its store, table and migration need
        # the database, and its page lives in the Overseer. Meetings too: the
        # one row where its Overseer pages and admin API meet basic auth,
        # where a meeting's owner is a real user and the admin is whoever
        # ADMIN_USER_EMAILS names (no roles).
        components=["htmx", "database", "inference", "secrets", "browser", "runner"],
        services=["auth", "meetings"],
        description="htmx web frontend with the auth service (auth pages)",
        expected_files=[
            "app/services/meetings/",
            "tests/web/test_overseer_meeting_series.py",
            "app/components/web_frontend/templates/pages/auth/login.html",
            "app/components/web_frontend/overseer_inference.py",
            "tests/web/test_overseer_inference.py",
            "app/components/secrets/store.py",
            "tests/components/test_secrets_store.py",
            # Its own revision, not swept into auth's.
            "alembic/versions/003_secrets.py",
            "app/components/web_frontend/static/js/auth.js",
            "app/components/frontend/main.py",
            "app/services/auth/",
        ],
        expected_docker_services=["webserver"],
        expected_pyproject_deps=["fastapi", "flet", "jinja2", "sqlmodel"],
    ),
    StackCombination(
        name="htmx_with_components",
        components=["htmx", "database", "worker", "redis"],
        description="htmx web frontend beside background processing infra",
        expected_files=[
            "app/components/web_frontend/main.py",
            "app/components/frontend/main.py",
            "app/components/worker/",
            "app/core/db.py",
        ],
        expected_docker_services=["webserver", "redis", "worker-system"],
        expected_pyproject_deps=["fastapi", "flet", "jinja2", "redis"],
    ),
    StackCombination(
        name="deploy_backups",
        # Deploy with a database and the scheduler: the nightly backup sent
        # off the server, recorded as a deploy event, and the restore
        # drill's checks on a copy of it.
        components=["deploy", "database", "scheduler"],
        services=[],
        description="Deploy with scheduled backups sent off the server",
        expected_files=[
            "app/services/system/offsite.py",
            "app/components/deploy/drill.py",
            "tests/services/test_offsite_backup.py",
        ],
        expected_docker_services=["webserver", "scheduler"],
        expected_pyproject_deps=["fastapi", "flet", "sqlmodel"],
    ),
    StackCombination(
        name="everything",
        # `storage` and voice ride here too: the storage card and the documents
        # card read the same totals, and a voice call prices its turns, so each
        # repeats a query only where both are built.
        components=[
            "database",
            "scheduler",
            "worker",
            "redis",
            "browser",
            "runner",
            "storage",
        ],
        # Every service, which is the point of the row: `documents` sits in
        # 6 of the 10 service pairs nothing used to build and `finance` in 5,
        # so carrying both here closes all ten at no new runner. See
        # tests/core/test_combination_coverage.py.
        services=[
            # Guest sign-in rides here too: it meets orgs and every service
            # an owner id reaches. Its pages are on ``finance_ai_rbac``.
            "auth[org,guest]",
            "ai[sqlite,voice]",
            "insights",
            "payment",
            "blog",
            "comms",
            "documents",
            "finance",
            "research",
            "tracker",
            "meetings",
        ],
        description="Kitchen sink: every service + all processing infra",
        expected_files=[
            "app/services/auth/",
            "app/components/backend/api/auth/guest.py",
            "app/services/auth/settings.py",
            "app/services/ai/",
            "app/services/insights/",
            "app/services/payment/",
            "app/services/blog/",
            "app/services/comms/",
            "app/services/documents/",
            "app/services/finance/",
            "app/services/research/",
            "app/services/tracker/",
            "app/services/meetings/",
            "app/core/db.py",
            "app/components/scheduler/",
            "app/components/worker/",
            "app/components/storage/s3.py",
            "app/services/ai/domains/voice/",
        ],
        expected_docker_services=[
            "webserver",
            "redis",
            "scheduler",
            "worker-system",
            "seaweedfs",
        ],
        expected_pyproject_deps=[
            "fastapi",
            "flet",
            "sqlmodel",
            "stripe",
            "apscheduler",
            "arq",
            "redis",
        ],
    ),
]


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_stack_generation_matrix(
    combination: StackCombination,
    get_generated_stack: Any,
) -> None:
    """Test generation of each valid stack combination."""
    # Get the pre-generated stack
    _, result = get_generated_stack(combination.name)

    # Assert generation succeeded (this was already validated during session setup)
    assert result.success, (
        f"Failed to generate {combination.description}\n"
        f"Return code: {result.returncode}\n"
        f"STDOUT: {result.stdout}\n"
        f"STDERR: {result.stderr}"
    )

    # Assert project directory was created
    assert result.project_path.exists(), (
        f"Project directory not created: {result.project_path}"
    )
    assert result.project_path.is_dir(), (
        f"Project path is not a directory: {result.project_path}"
    )


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_stack_file_structure(
    combination: StackCombination,
    get_generated_stack: Any,
) -> None:
    """Test that each stack has the correct file structure."""
    # Get the pre-generated stack
    _, result = get_generated_stack(combination.name)

    assert result.success, f"Failed to generate {combination.description}"

    # Validate file structure
    missing_files = validate_project_structure(
        result.project_path, combination.expected_files
    )
    assert not missing_files, (
        f"Missing expected files in {combination.description}:\n"
        + "\n".join(f"  - {file}" for file in missing_files)
    )


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_stack_docker_configuration(
    combination: StackCombination,
    get_generated_stack: Any,
) -> None:
    """Test that each stack has correct Docker Compose configuration."""
    # Get the pre-generated stack
    _, result = get_generated_stack(combination.name)

    assert result.success, f"Failed to generate {combination.description}"

    # Validate Docker Compose services
    missing_services = validate_docker_compose(
        result.project_path, combination.expected_docker_services
    )
    assert not missing_services, (
        f"Docker Compose issues in {combination.description}:\n"
        + "\n".join(f"  - {issue}" for issue in missing_services)
    )


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_stack_dependencies(
    combination: StackCombination,
    get_generated_stack: Any,
) -> None:
    """Test that each stack has correct Python dependencies."""
    # Get the pre-generated stack
    _, result = get_generated_stack(combination.name)

    assert result.success, f"Failed to generate {combination.description}"

    # Validate dependencies
    missing_deps = validate_pyproject_dependencies(
        result.project_path, combination.expected_pyproject_deps
    )
    assert not missing_deps, (
        f"Missing dependencies in {combination.description}:\n"
        + "\n".join(f"  - {dep}" for dep in missing_deps)
    )


def test_stack_combinations_comprehensive() -> None:
    """Test that we're covering all expected component combinations."""
    # Verify we have tests for basic patterns
    combination_names = {combo.name for combo in STACK_COMBINATIONS}

    # ``must_have`` pins the minimum matrix (component stacks + per-service
    # slices + kitchen sink). New combos can be added without breaking the
    # assertion, but removing any of these is a deliberate regression.
    # ``redis`` and ``database`` were intentionally dropped — both are
    # exercised transitively by larger rows (worker pulls redis; every
    # service-with-database row pulls database), so dedicated rows for
    # them only added pipeline-execution cost without unique coverage.
    must_have = {
        "base",
        "scheduler",
        "worker",
        "full",
        "auth_basic",
        "auth_org",
        "ai_langchain",
        "ai_service",
        "insights",
        "payment",
        "blog",
        "finance",
        "finance_auth",
        "comms",
        # The two htmx slices worth localizing: the frontend on its own, and
        # the frontend with auth (which is what pulls in the auth pages and
        # the auth JS). ``everything`` covers both transitively, but a focused
        # row says which half broke.
        "base_htmx",
        "htmx_auth",
        "everything",
    }
    missing = must_have - combination_names
    assert not missing, (
        f"Matrix missing required combinations: {missing}. Got: {combination_names}"
    )


def test_component_dependency_resolution() -> None:
    """Test that component dependencies are properly resolved."""
    # Worker should automatically include Redis
    worker_combo = next(c for c in STACK_COMBINATIONS if c.name == "worker")
    assert "redis" in worker_combo.expected_docker_services
    assert "redis" in worker_combo.expected_pyproject_deps

    # Scheduler should run standalone
    scheduler_combo = next(c for c in STACK_COMBINATIONS if c.name == "scheduler")
    assert "redis" not in scheduler_combo.expected_docker_services
    assert "redis" not in scheduler_combo.expected_pyproject_deps
    assert "apscheduler" in scheduler_combo.expected_pyproject_deps

    # Full stack should have both worker and scheduler capabilities
    full_combo = next(c for c in STACK_COMBINATIONS if c.name == "full")
    assert "worker-system" in full_combo.expected_docker_services
    assert "scheduler" in full_combo.expected_docker_services
    assert "arq" in full_combo.expected_pyproject_deps
    assert "apscheduler" in full_combo.expected_pyproject_deps


@pytest.mark.integration
@pytest.mark.parametrize(
    "combination",
    [c for c in STACK_COMBINATIONS if c.name == "worker"],
    ids=lambda x: x.name,
)
def test_stack_generation_output_messages(
    combination: StackCombination, get_generated_stack: Any
) -> None:
    """Test that CLI provides helpful output messages during generation.

    Parametrized on its stack so ``--shard`` keeps it with that stack's other
    tests, which generate it once."""
    _, result = get_generated_stack(combination.name)

    assert result.success

    # Should mention component inclusion
    assert "worker" in result.stdout.lower() or "worker" in result.stderr.lower()

    # Should indicate success
    success_indicators = ["✅", "success", "complete", "created"]
    output_text = (result.stdout + result.stderr).lower()
    assert any(indicator in output_text for indicator in success_indicators)
