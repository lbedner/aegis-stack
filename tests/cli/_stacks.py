"""The stacks the generation, validation and audit jobs build, and what each
must hold. Every row is a full ``aegis init``: add one only for coverage no
row here has (tests/CLAUDE.md)."""

from dataclasses import dataclass, field


@dataclass(frozen=True, kw_only=True)
class StackCombination:
    """What it holds beside what every stack does (``test_stack_generation``).
    ``containers`` is every other service its compose file defines; ``files``
    and ``dependencies`` are the telling ones."""

    name: str
    components: list[str]
    services: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    containers: set[str] = field(default_factory=set)
    dependencies: list[str] = field(default_factory=list)

    @property
    def project_name(self) -> str:
        """What ``aegis init`` is given."""
        return f"test-{self.name}"

    @property
    def project_slug(self) -> str:
        """The script it installs: init hyphenates underscores."""
        return self.project_name.replace("_", "-")


STACK_COMBINATIONS = [
    StackCombination(
        name="base",
        components=[],
    ),
    # ``redis`` stack dropped from the matrix — ``worker`` and ``full`` both
    # pull redis transitively, so a redis-only row added no unique coverage.
    StackCombination(
        name="scheduler",
        components=["scheduler"],
        files=[
            "app/components/scheduler/",
            "app/entrypoints/scheduler.py",
        ],
        containers={"scheduler"},
        dependencies=["apscheduler"],
    ),
    StackCombination(
        name="storage",
        components=["storage"],
        files=[
            "app/components/storage/s3.py",
            "app/components/frontend/dashboard/cards/storage_card.py",
            "app/components/frontend/dashboard/modals/storage_modal.py",
            "tests/components/test_storage_s3.py",
        ],
        containers={"seaweedfs"},
        dependencies=["boto3"],
    ),
    StackCombination(
        name="browser",
        components=["browser"],
        files=[
            "app/components/browser/client.py",
            "app/components/browser/settings.py",
            "app/components/browser/health.py",
            "tests/components/test_browser.py",
        ],
        containers={"browser"},
        dependencies=["playwright"],
    ),
    StackCombination(
        name="runner",
        # Without meetings: any service can ask a run of a coding agent.
        components=["runner"],
        files=[
            "app/components/runner/runs.py",
            "app/components/runner/client.py",
            "app/components/backend/api/runner.py",
            "app/cli/runner.py",
            "app/components/frontend/dashboard/cards/runner_card.py",
            "app/components/frontend/dashboard/modals/runner_modal.py",
            "tests/components/test_runner.py",
            "alembic/versions/001_runner.py",
        ],
        dependencies=["sqlmodel", "alembic"],
    ),
    StackCombination(
        name="documents_worker",
        components=["worker", "database"],
        services=["documents"],
        files=[
            "app/components/worker/",
            "app/services/documents/domains/extraction/dispatch.py",
            "app/services/documents/domains/extraction/jobs.py",
            "app/components/worker/tasks/document_tasks.py",
            "alembic/versions/001_documents.py",
        ],
        containers={"redis", "worker-load-test", "worker-system"},
        dependencies=["arq", "pypdfium2"],
    ),
    StackCombination(
        name="worker",
        components=["worker"],
        files=[
            "app/components/worker/",
        ],
        containers={"redis", "worker-load-test", "worker-system"},
        dependencies=["arq", "redis"],
    ),
    StackCombination(
        name="full",
        components=["worker", "scheduler"],
        files=[
            "app/components/worker/",
            "app/components/scheduler/",
            "app/entrypoints/scheduler.py",
        ],
        containers={"redis", "scheduler", "worker-load-test", "worker-system"},
        dependencies=["arq", "apscheduler", "redis"],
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
        files=[
            "app/services/auth/",
            "app/components/backend/api/auth/",
        ],
    ),
    StackCombination(
        name="auth_org",
        # Carries `oauth` too: the provider flow, its own user-service path
        # and its test file are all gated behind that flag, and nothing in
        # the matrix set it - so a generated oauth stack shipped a lint
        # failure (N818) that no job could see.
        components=["database"],
        services=["auth[org,oauth]"],
        files=[
            "app/services/auth/",
            "app/core/db.py",
            "app/models/org.py",
            "app/services/auth/domains/orgs/organizations.py",
        ],
        dependencies=["sqlmodel"],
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
        files=[
            "app/services/ai/",
            "app/services/rag/",
            "app/components/backend/api/rag/",
            "app/cli/rag/",
            "app/core/db.py",
        ],
        dependencies=["pydantic-ai-slim"],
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
        files=[
            "app/services/rag/embedders.py",
            "app/components/frontend/dashboard/modals/inference_modal/",
            "app/components/frontend/dashboard/cards/inference_card.py",
            "app/components/inference/ollama.py",
            "tests/components/test_inference.py",
            "app/services/system/health_inference.py",
            "tests/components/frontend/test_inference_model_table.py",
        ],
        dependencies=["pydantic-ai-slim"],
    ),
    StackCombination(
        name="inference_docker",
        # The component on its own, no AI service: the Ollama client, health
        # check and dashboard stand alone, and the container ships.
        components=["inference[docker]"],
        files=[
            "app/components/inference/ollama.py",
            "app/components/inference/activity.py",
            "app/services/system/health_inference.py",
            "tests/components/test_inference.py",
        ],
        containers={"ollama"},
    ),
    StackCombination(
        name="inference_llamacpp",
        # The second engine in docker, with the AI provider that chats with
        # it: llama-server's container in place of Ollama's. And a second
        # llama-server that embeds for RAG, so the app holds no model.
        components=["inference[llamacpp,docker,embeddings]"],
        services=["ai[pydantic-ai,sqlite,llamacpp,rag]"],
        files=[
            "app/components/inference/llamacpp.py",
            "tests/_fake_llamacpp.py",
            "app/services/system/health_inference.py",
            "app/services/rag/embedders.py",
        ],
        containers={"embeddings", "llamacpp"},
        dependencies=["pydantic-ai-slim"],
    ),
    StackCombination(
        name="inference_splash",
        # The third engine, with the AI provider that chats with it: on
        # the host alone (it runs on Metal), so no container ships.
        components=["inference[splash]"],
        services=["ai[pydantic-ai,sqlite,splash]"],
        files=[
            "app/components/inference/splash.py",
            "tests/_fake_splash.py",
            "app/services/system/health_inference.py",
        ],
        dependencies=["pydantic-ai-slim"],
    ),
    StackCombination(
        name="inference_no_chat",
        # No chat model server: a hosted provider chats, and the component
        # runs only its embeddings server, which RAG embeds through.
        components=["inference[no_chat,embeddings]"],
        services=["ai[pydantic-ai,sqlite,anthropic,rag]"],
        files=[
            "app/components/inference/engine.py",
            "app/services/system/health_inference.py",
            "app/services/rag/embedders.py",
        ],
        containers={"embeddings"},
        dependencies=["pydantic-ai-slim"],
    ),
    StackCombination(
        name="inference_speech",
        # A speech and a hearing server beside Ollama, all in docker: their
        # containers, the speech server's health under the inference check,
        # and its Overseer page.
        components=["htmx", "inference[docker,kokoro_fastapi,speaches]"],
        files=[
            "app/core/speech_server.py",
            "app/services/system/health_speech.py",
            "app/components/web_frontend/templates/pages/overseer/inference/_speech_overview.html",
            "tests/core/test_speech_server.py",
            "app/services/system/health_hearing.py",
            "app/services/system/health_embeddings.py",
            "app/components/web_frontend/overseer_inference_hearing.py",
            "app/components/web_frontend/templates/pages/overseer/inference/_hearing_overview.html",
        ],
        containers={"kokoro-fastapi", "ollama", "socket-proxy", "speaches"},
    ),
    StackCombination(
        name="deploy",
        # The compose target on its own: the socket proxy and the docker
        # runtime backend the Overseer reads through it.
        components=["deploy"],
        files=[
            "app/components/deploy/__init__.py",
        ],
        containers={"socket-proxy"},
    ),
    StackCombination(
        name="mcp_finance",
        # MCP over stdio serving finance's read tools, without the AI
        # service: the registry is core, so the tools need no agent.
        components=["database", "scheduler", "mcp"],
        services=["finance"],
        files=[
            "app/components/mcp/__init__.py",
            "app/components/mcp/server.py",
            "app/cli/mcp_cli.py",
            "app/components/mcp/activity.py",
            "tests/components/test_mcp.py",
        ],
        containers={"scheduler"},
        dependencies=["fastmcp"],
    ),
    StackCombination(
        name="ai_langchain",
        # finance too: its analyst is the AI service's main framework-
        # specific consumer, and its langchain branch was never built.
        # Voice and htmx: live calls are Pydantic AI's, and their files once
        # shipped here too, where ``pydantic_ai`` is not installed.
        components=["database", "scheduler", "htmx"],
        services=["ai[sqlite,langchain,openai,voice]", "finance"],
        files=[
            "app/services/ai/",
            "app/services/finance/",
            "tests/services/ai/test_langchain_turns.py",
        ],
        containers={"scheduler", "socket-proxy"},
        dependencies=["langchain-openai"],
    ),
    StackCombination(
        name="ai_voice",
        components=[],
        services=["ai[voice]"],
        files=[
            "app/services/ai/domains/voice/stt/service.py",
            "app/services/ai/domains/voice/tts/service.py",
        ],
        dependencies=["pydantic-ai-slim"],
    ),
    StackCombination(
        name="ai_evals",
        components=["database"],
        services=["ai[sqlite,evals]"],
        files=[
            "app/services/ai/domains/evals/runner.py",
            "evals/starter.yaml",
        ],
        dependencies=["pydantic-ai-slim"],
    ),
    # Dramatiq registers its system tasks its own way, and with no scheduler
    # the worker binds no job tasks: no other stack has either.
    StackCombination(
        name="ai_evals_dramatiq",
        components=["worker[dramatiq]", "database"],
        services=["ai[sqlite,evals]"],
        files=["app/components/worker/queues/system.py"],
        containers={"redis", "worker-load-test", "worker-system"},
        dependencies=["dramatiq", "pydantic-ai-slim"],
    ),
    StackCombination(
        name="insights",
        # Every source, not the default two: `plausible` and `reddit` have
        # collectors of their own that nothing generated.
        components=["database", "scheduler", "htmx"],
        services=["insights[github,pypi,plausible,reddit]"],
        files=[
            "app/services/insights/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        containers={"scheduler", "socket-proxy"},
        dependencies=["apscheduler"],
    ),
    StackCombination(
        name="insights_per_user",
        components=["database", "scheduler"],
        services=["auth[org]", "insights[per_user]"],
        files=[
            "app/services/insights/",
            "app/services/insights/domains/projects.py",
            "app/services/auth/",
            "app/core/db.py",
            "app/core/encryption.py",
            "app/core/github.py",
            "app/components/scheduler/",
        ],
        containers={"scheduler"},
        dependencies=["apscheduler"],
    ),
    StackCombination(
        name="payment",
        components=["database", "htmx"],
        services=["payment"],
        files=[
            "app/services/payment/",
            "app/core/db.py",
        ],
        containers={"socket-proxy"},
        dependencies=["stripe"],
    ),
    StackCombination(
        name="blog",
        components=["database", "htmx"],
        services=["blog"],
        files=[
            "app/services/blog/",
            "app/components/backend/api/blog/",
            "app/core/db.py",
        ],
        containers={"socket-proxy"},
        dependencies=["sqlmodel"],
    ),
    StackCombination(
        name="research",
        # The service on its own: no auth (every watch unowned) and no
        # scheduler (a watch refreshes when asked). ``everything`` carries it
        # with every other service.
        components=["database", "htmx"],
        services=["research"],
        files=[
            "app/services/research/",
            "app/components/backend/api/research/",
            "app/cli/research.py",
            "app/core/db.py",
            "alembic/versions/001_research.py",
        ],
        containers={"socket-proxy"},
        dependencies=["sqlmodel", "alembic"],
    ),
    StackCombination(
        name="tracker",
        # No auth: read with the pasted token. ``everything`` carries it with
        # sign-in, a scheduler and a worker.
        components=["database", "htmx"],
        services=["tracker[github]"],
        files=[
            "app/services/tracker/",
            "app/core/github.py",
            "app/components/backend/api/tracker/",
            "app/cli/tracker.py",
            "app/cli/changes_cli.py",
            "alembic/versions/001_tracker.py",
            "alembic/versions/002_change_queue.py",
        ],
        containers={"socket-proxy"},
        dependencies=["sqlmodel", "alembic"],
    ),
    StackCombination(
        name="meetings",
        # The service on its own: no auth (every meeting unowned). It brings
        # the browser component the bot joins through.
        components=["database", "htmx", "browser", "runner"],
        services=["meetings"],
        files=[
            "app/services/meetings/",
            "app/cli/meetings.py",
            "app/components/browser/client.py",
            "app/components/runner/runs.py",
            "app/components/web_frontend/overseer_runner.py",
            "app/core/db.py",
            "alembic/versions/001_meetings.py",
        ],
        containers={"browser", "socket-proxy"},
        dependencies=["sqlmodel", "alembic", "playwright"],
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
        files=[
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
        containers={"socket-proxy"},
        dependencies=["sqlmodel", "alembic"],
    ),
    StackCombination(
        name="finance",
        # Finance requires database + scheduler; auth is optional (owner FK
        # via finance_auth_link when present). This row proves standalone.
        components=["database", "scheduler"],
        services=["finance"],
        files=[
            "app/services/finance/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        containers={"scheduler"},
        dependencies=["sqlmodel"],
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
        files=[
            "app/services/finance/",
            "app/services/auth/",
            "app/core/db.py",
            "app/components/scheduler/",
        ],
        containers={"scheduler"},
        dependencies=["sqlmodel"],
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
        files=[
            "app/services/finance/",
            "app/components/backend/api/finance/analyst.py",
            "tests/services/test_finance_clock.py",
            "app/core/db.py",
            "app/components/web_frontend/guest_chat.py",
            "tests/web/test_guest_login.py",
        ],
        containers={"scheduler", "socket-proxy"},
        dependencies=["sqlmodel", "pydantic-ai-slim"],
    ),
    StackCombination(
        name="comms",
        components=["htmx"],
        services=["comms"],
        files=[
            "app/services/comms/",
        ],
        containers={"socket-proxy"},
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
        files=[
            "app/components/web_frontend/overseer_ai_agents.py",
            "app/components/web_frontend/main.py",
            "app/components/web_frontend/templates/pages/landing.html",
            "app/components/frontend/main.py",
            "package.json",
            "tailwind.config.js",
            "app/components/deploy/",
        ],
        containers={"socket-proxy"},
        dependencies=["jinja2"],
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
        files=[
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
        containers={"browser", "socket-proxy"},
        dependencies=["jinja2", "sqlmodel"],
    ),
    StackCombination(
        name="htmx_with_components",
        components=["htmx", "database", "worker", "redis"],
        files=[
            "app/components/web_frontend/main.py",
            "app/components/frontend/main.py",
            "app/components/worker/",
            "app/core/db.py",
        ],
        containers={"redis", "socket-proxy", "worker-load-test", "worker-system"},
        dependencies=["jinja2", "redis"],
    ),
    StackCombination(
        name="deploy_backups",
        # Deploy with a database and the scheduler: the nightly backup sent
        # off the server, recorded as a deploy event, and the restore
        # drill's checks on a copy of it.
        components=["deploy", "database", "scheduler"],
        files=[
            "app/services/system/offsite.py",
            "app/components/deploy/drill.py",
            "tests/services/test_offsite_backup.py",
        ],
        containers={"scheduler", "socket-proxy"},
        dependencies=["sqlmodel"],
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
        files=[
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
        containers={
            "browser",
            "redis",
            "scheduler",
            "seaweedfs",
            "worker-load-test",
            "worker-meetings",
            "worker-system",
        },
        dependencies=["sqlmodel", "stripe", "apscheduler", "arq", "redis"],
    ),
]
