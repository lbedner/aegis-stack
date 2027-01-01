"""
Service registry and specifications for Aegis Stack.

This module defines all available services (auth, payment, AI, etc.), their dependencies,
and metadata used for project generation and validation.
"""

from dataclasses import dataclass
from typing import Any

from ..constants import (
    AIFrameworks,
    AIProviders,
    AnswerKeys,
    AuthLevels,
    ComponentNames,
    InferenceEngines,
    PaymentProviders,
    StorageBackends,
)
from .component_files import AI_LIVE_CALLS, AI_PERSISTENCE, AI_PYDANTIC, group_on
from .file_manifest import FileManifest
from .migration_generator import (
    AGENT_ASKS_MIGRATION,
    AGENT_PROMPTS_MIGRATION,
    AGENT_UNASKED_MIGRATION,
    AGENTS_MIGRATION,
    AI_MIGRATION,
    AUTH_MIGRATION,
    AUTH_RBAC_MIGRATION,
    AUTH_TOKENS_MIGRATION,
    BLOG_MIGRATION,
    CHANGE_QUEUE_MIGRATION,
    DOCUMENTS_MIGRATION,
    EVALS_MIGRATION,
    FINANCE_AUTH_LINK_MIGRATION,
    FINANCE_MIGRATION,
    INSIGHTS_MIGRATION,
    KNOWLEDGE_MIGRATION,
    MEETINGS_MIGRATION,
    ORG_MIGRATION,
    PAYMENT_AUTH_LINK_MIGRATION,
    PAYMENT_EVERY_PLAN_MIGRATION,
    PAYMENT_MIGRATION,
    RESEARCH_MIGRATION,
    SENTIMENT_MIGRATION,
    TRACKER_MIGRATION,
    VOICE_MIGRATION,
    VOICE_WRITES_CURRENCY_MIGRATION,
)
from .option_spec import OptionMode, OptionSpec, multi_values
from .plugins.spec import (
    FrontendWidgetWiring,
    PartCategory,
    PluginKind,
    PluginSpec,
    PluginWiring,
    ReadmeWiring,
    RouterWiring,
    SymbolWiring,
)
from .stack_rules import (
    backend_database,
    brought_inference,
    engine_database,
    local_engine_rule,
    stranded,
)


@dataclass(kw_only=True)
class ServiceSpec(PluginSpec):
    """Service-flavoured PluginSpec — back-compat alias for pre-R2 callers.

    Subclasses ``PluginSpec`` and pins ``kind`` to ``SERVICE`` by default, so
    ``ServiceSpec(name=..., type=..., description=...)`` still works without
    naming the kind. R2 of the plugin system refactor; see
    ``aegis/core/plugin_spec.py`` for the unified type.

    ``kw_only=True`` is required: ``PluginSpec`` has a required ``kind`` field
    followed by defaulted fields, and overriding ``kind`` with a default in
    this subclass would otherwise violate the "required field after default"
    dataclass rule. Pre-R2 callers all used keyword construction (verified
    by AST scan), so no real call sites are affected.
    """

    kind: PluginKind = PluginKind.SERVICE


# The Overseer's Evals section: listed under both ``include_htmx`` and
# ``ai_evals``, as it needs the frontend and the harness both.
EVALS_PAGES = [
    "app/components/web_frontend/overseer_ai_evals.py",
    "app/components/web_frontend/overseer_ai_evals_datasets.py",
    "app/components/web_frontend/routes/partials/overseer_ai_evals.py",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_case.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_compare.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_dataset.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_datasets.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_macros.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_new.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_run.html",
    "app/components/web_frontend/templates/pages/overseer/ai/_evals_runs.html",
    "tests/web/test_overseer_ai_evals.py",
]

# The tests of the voice pages, and of a live call's: listed under
# ``include_htmx`` too, as each needs the frontend and what it tests both.
VOICE_PAGE_TESTS = [
    "tests/web/test_chat_voices.py",
    "tests/web/test_chat_calls.py",
    "tests/web/voice_dialog.py",
    "tests/web/test_overseer_voice_models.py",
    "tests/web/test_overseer_voice_profiles.py",
    "tests/web/test_overseer_voice_editor.py",
    "tests/web/test_overseer_voice_clips.py",
    "tests/web/voice_page.py",
    "tests/web/test_voice_dialog_reads_never_wait.py",
]
CALL_PAGE_TESTS = [
    "tests/web/test_chat_live.py",
    "tests/web/test_chat_live_relay.py",
    "tests/web/test_chat_call_pages.py",
]


def engine_change(
    answers: dict[str, Any], update: dict[str, Any], *, installed: bool
) -> dict[str, str]:
    """What else changes when ``update`` names the inference engine of a
    project with the AI service (``answers``): on a switch (``installed``),
    its local provider moves to the new engine. Raises ``ValueError`` where
    the AI service would be left without something it runs on: a local
    provider beside a first add of another engine or a switch to none, or
    a RAG that embeds through Ollama with no Ollama, embeddings server or
    OpenAI after it."""
    chosen = multi_values(answers.get(AnswerKeys.AI_PROVIDERS))
    has_ai = answers.get(AnswerKeys.include_key(AnswerKeys.SERVICE_AI)) is True
    if not has_ai or not chosen:
        return {}
    engine = update[AnswerKeys.INFERENCE_ENGINE]
    rule = local_engine_rule(chosen, engine)
    if rule and (not installed or engine == InferenceEngines.NONE):
        raise ValueError(rule)
    if not installed:
        return {}
    moved = list(dict.fromkeys(engine if p in AIProviders.LOCAL else p for p in chosen))
    change = {AnswerKeys.AI_PROVIDERS: ",".join(moved)}
    if rule := stranded(answers, {**answers, **update, **change}):
        raise ValueError(rule)
    return change


# A meeting's Tracked tab in Overseer: it takes both the tracker and the htmx
# frontend, so both groups name it.
_MEETINGS_TRACKED_PAGE = (
    "app/components/web_frontend/routes/partials/overseer_meeting_tracked.py",
    "app/components/web_frontend/templates/pages/overseer/meetings/_tracked_body.html",
    "tests/web/test_overseer_meeting_tracked.py",
)

SERVICES: dict[str, ServiceSpec] = {
    "auth": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/auth, sign-in page at /login, CLI group `auth`",
            cli_groups=["auth"],
            first_steps=[
                "Create a first user: `uv run <project_slug> auth create-test-user`"
            ],
        ),
        name="auth",
        category=PartCategory.APP,
        order=10,
        docs_path="services/auth",
        marker_path="app/services/auth",
        description="Persistent sessions with refresh-token rotation, GitHub/Google sign-in, RBAC, multi-tenant Organizations",
        long_description=(
            "Complete user management with JWT authentication, session "
            "cookies, and refresh-token rotation. Three levels: basic "
            "email/password, RBAC roles and permissions, or multi-tenant "
            "organizations. Includes registration, login, and an admin "
            "dashboard tab."
        ),
        required_components=[ComponentNames.BACKEND, ComponentNames.DATABASE],
        # Round 7 wiring: routers + dashboard card/modal. Mirrors what
        # ``app/components/backend/api/routing.py.jinja`` and the
        # ``cards/__init__.py.jinja`` / ``modals/__init__.py.jinja``
        # currently inject via Jinja conditionals on include_auth /
        # include_oauth / include_auth_org. Predicates here read those
        # same flags from the merged options dict (see PluginWiring docs).
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.auth.router",
                    symbol="router",
                    alias="auth_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.auth.oauth",
                    symbol="router",
                    alias="oauth_router",
                    prefix="/api/v1",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_OAUTH)),
                ),
                RouterWiring(
                    module="app.components.backend.api.auth.guest",
                    symbol="router",
                    alias="guest_router",
                    prefix="/api/v1",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_GUEST)),
                ),
                RouterWiring(
                    module="app.components.backend.api.orgs.router",
                    symbol="router",
                    alias="org_router",
                    prefix="/api/v1",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_ORG)),
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.auth_card",
                    symbol="AuthCard",
                    modal_id="service_auth",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.auth_modal",
                    symbol="AuthDetailDialog",
                    modal_id="service_auth",
                ),
            ],
            # FastAPI dependency providers — service-facade deps that
            # take an AsyncSession and return a service instance. These
            # used to live inline in the shared deps.py.jinja behind
            # ``{% if include_auth %}`` blocks. Round 7.x moves them
            # into ``app/services/auth/deps.py.jinja`` (Option-1 refactor),
            # and the shared template just imports them via this list.
            #
            # Org-scoped providers gate on ``include_auth_org`` because
            # the org/membership/invite tables only exist at that auth
            # level.
            deps_providers=[
                # Rate-limit deps live in
                # ``app.components.backend.security.rate_limit`` (issue #686
                # — the original ``middleware/rate_limit.py`` placement was
                # misleading because it isn't ASGI middleware). Re-exported
                # here so route handlers can ``from
                # app.components.backend.api.deps import login_rate_limit``.
                SymbolWiring(
                    module="app.components.backend.security.rate_limit",
                    symbol="login_rate_limit",
                ),
                SymbolWiring(
                    module="app.components.backend.security.rate_limit",
                    symbol="password_reset_rate_limit",
                ),
                SymbolWiring(
                    module="app.components.backend.security.rate_limit",
                    symbol="register_rate_limit",
                ),
                SymbolWiring(
                    module="app.components.backend.security.rate_limit",
                    symbol="resend_verification_rate_limit",
                ),
                SymbolWiring(
                    module="app.services.auth.deps",
                    symbol="get_user_service",
                ),
                SymbolWiring(
                    module="app.services.auth.deps",
                    symbol="get_org_service",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_ORG)),
                ),
                SymbolWiring(
                    module="app.services.auth.deps",
                    symbol="get_membership_service",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_ORG)),
                ),
                SymbolWiring(
                    module="app.services.auth.deps",
                    symbol="get_invite_service",
                    when=lambda opts: bool(opts.get(AnswerKeys.AUTH_ORG)),
                ),
            ],
        ),
        # R4-A: migrations declared on the spec. Pre-R4 these lived in a
        # MIGRATION_SPECS dict literal in migration_generator.py; that dict
        # is now derived from this list (and from the migrations field on
        # the AI / payment / insights specs).
        migrations=[
            AUTH_MIGRATION,
            AUTH_RBAC_MIGRATION,
            ORG_MIGRATION,
            AUTH_TOKENS_MIGRATION,
        ],
        # Bracket-syntax options: auth[level, engine, oauth, guest]
        # e.g. auth[rbac], auth[org,postgres], auth[basic,oauth], auth[guest]
        options=[
            OptionSpec(
                name="level",
                mode=OptionMode.SINGLE,
                choices=list(AuthLevels.ALL),
                answer_key=AnswerKeys.AUTH_LEVEL,
                ordered=True,
                default=AuthLevels.BASIC,
                about="guided.choice.auth",
            ),
            OptionSpec(
                name="engine",
                mode=OptionMode.SINGLE,
                choices=[StorageBackends.SQLITE, StorageBackends.POSTGRES],
                default=None,
                # Auto-add engine-specific database; service_resolver
                # normalisation drops the plain `database` already in
                # required_components when a bracket variant is added.
                auto_requires=engine_database,
            ),
            OptionSpec(
                name="oauth",
                mode=OptionMode.FLAG,
                choices=["oauth"],
                answer_key=AnswerKeys.AUTH_OAUTH,
                default=False,
            ),
            OptionSpec(
                name="guest",
                mode=OptionMode.FLAG,
                choices=["guest"],
                answer_key=AnswerKeys.AUTH_GUEST,
                default=False,
            ),
        ],
        # Mirrors the ``{%- if include_auth %}`` + cross-service blocks in
        # pyproject.toml.jinja. Auth contributes ``alembic`` (auth has
        # migrations) and ``email-validator`` (User.email is EmailStr).
        # Order matches the legacy render for byte-parity.
        pyproject_deps=[
            "python-jose[cryptography]==3.5.0",
            "bcrypt>=4.0.0,<6",
            # Order matches the legacy pyproject.toml.jinja template's
            # block order so the plugin-renderer / legacy parity test
            # (test_pyproject_deps_parity) keeps passing.
            # (python-multipart is core now - the pastebox ships it.)
            "alembic==1.16.5",
            "email-validator==2.2.0",
        ],
        # Options of a service that is gone would keep what they gate: the
        # router's import of a sign-in module that was deleted.
        reset_answers_on_remove={
            AnswerKeys.AUTH_LEVEL: "basic",
            AnswerKeys.AUTH_RBAC: False,
            AnswerKeys.AUTH_ORG: False,
            AnswerKeys.AUTH_OAUTH: False,
            AnswerKeys.AUTH_GUEST: False,
        },
        template_files=[
            "app/components/backend/api/auth/",
            "app/models/user.py",
            "app/models/org.py",
            "app/services/auth/",
            "app/services/system/ui_auth.py",
            "app/core/security.py",
            # Frontend auth scaffolding (login/register/session views and
            # the auth-shell controls). Missing from this list meant
            # ``aegis add-service auth`` never rendered these on an
            # existing project — see issue #686.
            "app/components/frontend/auth/",
            "app/components/frontend/controls/auth/",
        ],
        files=FileManifest(
            # Mirrors cleanup_components() lines 486-499 (auth NOT enabled)
            # PLUS lines 685-692 (auth dashboard cleanup, same condition).
            # alembic removal is cross-spec (line 707-720), stays inline.
            primary=[
                "app/components/backend/api/auth",
                "app/models/user.py",
                "app/services/auth",
                "app/services/system/ui_auth.py",
                "app/core/security.py",
                "app/cli/auth.py",
                "tests/cli/test_auth_cli.py",
                ".claude/skills/protect-an-endpoint",
                "tests/api/test_auth_endpoints.py",
                "tests/_bearer.py",
                "tests/services/test_auth_integration.py",
                "tests/services/test_user_deletion_hooks.py",
                "tests/services/test_auth_jobs.py",
                "tests/services/test_ui_auth.py",
                # Goal service is auth-coupled (Goal.user_id FK to user table);
                # cleanup_components removes it on the auth-off path. Note: it
                # is also removed on the insights-off path (kept consistent
                # there too), so duplicate removal is fine — apply_cleanup_path
                # is idempotent on missing files.
                "tests/services/test_goal_service.py",
                # Frontend dashboard files
                "app/components/frontend/dashboard/cards/auth_card.py",
                "app/components/frontend/dashboard/modals/auth_modal.py",
                "app/components/frontend/dashboard/modals/auth_users_tab.py",
                "app/components/frontend/dashboard/modals/auth_sessions_tab.py",
                # Frontend auth views + controls (mirrors the template_files
                # entries above so disabling auth removes them).
                "app/components/frontend/auth",
                "app/components/frontend/controls/auth",
                # Entirely-gated stubs (templates wrapped in
                # ``{% if include_auth %}``). Removing them at init means a
                # later ``aegis add-service auth`` writes fresh content
                # instead of seeing empty files and bailing — see #686.
                "app/models/refresh_token.py",
                "tests/components/test_frontend_auth_session.py",
                "tests/services/test_refresh_service.py",
                "tests/services/test_user_lookup_queries.py",
                "tests/test_factories_demo.py",
            ],
            # Option-gated files live in extras, not primary: the add path
            # copies an extras group only when its answer key is truthy
            # (``get_component_files(answers=...)``), while removal and the
            # spec-off init cleanup always cover the full footprint. Keeping
            # these in primary shipped org stubs and htmx login pages into
            # basic/non-htmx projects (issue #814).
            extras={
                # Org sub-feature files. The narrower "auth ON but auth_org
                # OFF" cleanup in cleanup_components() gates inline (on two
                # answers) and removes this list.
                "include_auth_org": [
                    "app/models/org.py",
                    "app/services/auth/domains/orgs",
                    "app/components/backend/api/orgs",
                    "app/components/frontend/dashboard/modals/auth_orgs_tab.py",
                    "tests/services/test_org_integration.py",
                    "tests/api/test_org_endpoints.py",
                ],
                # OAuth sign-in. Its middleware and tests are owned by no
                # spec; the shared-file engine renders those per answer.
                "include_oauth": [
                    "app/components/backend/api/auth/oauth.py",
                    "app/components/backend/api/auth/oauth_clients.py",
                    "app/components/backend/api/auth/oauth_connect.py",
                    "app/components/frontend/controls/auth/oauth_button.py",
                ],
                # Guest sign-in: one shared account, a session per visitor.
                "include_auth_guest": [
                    "app/components/backend/api/auth/guest.py",
                    "app/services/auth/domains/sessions/guest.py",
                    "app/services/auth/settings.py",
                    "app/components/backend/security/turnstile.py",
                    "tests/api/test_guest_sign_in.py",
                ],
                # The web frontend's auth pages: sign-in and registration,
                # Overseer's login, refusal and Auth page. Overseer itself
                # ships with the web frontend (``overseer_access`` makes it
                # admins only with auth, open without); dropping either auth
                # or htmx removes these.
                "include_htmx": [
                    "app/components/web_frontend/templates/pages/auth",
                    "app/components/web_frontend/templates/pages/overseer/auth",
                    "app/components/web_frontend/templates/pages/overseer/login.html",
                    "app/components/web_frontend/templates/pages/overseer/forbidden.html",
                    "app/components/web_frontend/templates/components/auth_macros.html",
                    "app/components/web_frontend/static/js/auth.js",
                    "app/components/web_frontend/overseer_auth.py",
                    "app/components/web_frontend/routes/partials/overseer_auth.py",
                    "tests/web/test_login_refusals.py",
                    "tests/web/test_auth_js_streams.py",
                    "tests/web/test_overseer_auth.py",
                    "tests/web/test_overseer_admin_gate.py",
                ],
            },
        ),
    ),
    "ai": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/ai, chat on the dashboard, CLI groups `ai`, `llm`, `agents`",
            cli_groups=["ai", "llm", "agents", "context-modules"],
            env_groups=["AI SERVICE CONFIGURATION", "RAG SERVICE CONFIGURATION"],
            first_steps=[
                "Pick a provider: `uv run <project_slug> ai use-provider <provider>`",
                "Ask it something from the dashboard chat panel",
            ],
        ),
        name="ai",
        auto_requires=brought_inference,
        # A re-add starts from what it asks for, not the capabilities of
        # the service removed.
        reset_answers_on_remove={
            AnswerKeys.AI_RAG: False,
            AnswerKeys.AI_RAG_EMBED_SERVER: False,
            AnswerKeys.AI_VOICE: False,
            AnswerKeys.AI_EVALS: False,
        },
        title="AI",
        category=PartCategory.AI,
        order=20,
        docs_path="services/ai",
        marker_path="app/services/ai",
        description="Conversational agents, RAG, model catalog, TTS and STT (PydanticAI / LangChain across 7 providers)",
        long_description=(
            "A complete AI platform: multi-provider chat, a database-"
            "driven agent registry with tools and context modules, an LLM "
            "catalog with roughly 2000 models, cost tracking with usage "
            "analytics, sentiment analytics, optional RAG for codebase-"
            "aware conversations, and optional voice (TTS/STT). Pick "
            "Pydantic AI or LangChain as the framework."
        ),
        required_components=[ComponentNames.BACKEND],
        # Round 7 wiring: 4 conditional routers + dashboard card/modal.
        # Predicates read both this plugin's options ("voice", "rag")
        # and broader project state ("ai_backend", "ollama_mode") from
        # the merged opts dict. Mirrors routing.py.jinja lines 21-29 +
        # 65-73.
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.ai.router",
                    symbol="router",
                    alias="ai_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.voice.router",
                    symbol="router",
                    alias="voice_router",
                    prefix="/api/v1",
                    when=lambda opts: bool(opts.get("ai_voice")),
                ),
                RouterWiring(
                    module="app.components.backend.api.llm.router",
                    symbol="router",
                    alias="llm_router",
                    prefix="/api/v1",
                    # Persistence only: the catalog is provider-agnostic,
                    # and the CLI llm command + Cloud Catalog tab (which
                    # call this API) ship on every DB-backed stack.
                    when=lambda opts: group_on(AI_PERSISTENCE, opts),
                ),
                RouterWiring(
                    module="app.components.backend.api.rag.router",
                    symbol="router",
                    alias="rag_router",
                    prefix="/api/v1",
                    when=lambda opts: bool(opts.get("ai_rag")),
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.ai_card",
                    symbol="AICard",
                    modal_id="service_ai",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.ai_modal",
                    symbol="AIDetailDialog",
                    modal_id="service_ai",
                ),
            ],
        ),
        # R4-A: migrations declared on the spec.
        migrations=[
            AI_MIGRATION,
            AGENTS_MIGRATION,
            AGENT_PROMPTS_MIGRATION,
            AGENT_ASKS_MIGRATION,
            AGENT_UNASKED_MIGRATION,
            KNOWLEDGE_MIGRATION,
            SENTIMENT_MIGRATION,
            VOICE_MIGRATION,
            VOICE_WRITES_CURRENCY_MIGRATION,
            EVALS_MIGRATION,
            # Shared with finance: either one brings the propose/approve queue.
            CHANGE_QUEUE_MIGRATION,
        ],
        # Bracket-syntax options: ai[framework, backend, providers..., flags...]
        # e.g. ai[langchain,sqlite,openai], ai[pydantic-ai,postgres,rag,voice]
        options=[
            OptionSpec(
                name="framework",
                mode=OptionMode.SINGLE,
                choices=list(AIFrameworks.ALL),
                default=AIFrameworks.PYDANTIC_AI,
                answer_key=AnswerKeys.AI_FRAMEWORK,
                about="guided.choice.framework",
            ),
            OptionSpec(
                name="backend",
                mode=OptionMode.SINGLE,
                choices=[
                    StorageBackends.MEMORY,
                    StorageBackends.SQLITE,
                    StorageBackends.POSTGRES,
                ],
                default=StorageBackends.MEMORY,
                answer_key=AnswerKeys.AI_BACKEND,
                # Nothing is kept in memory, so a project may persist it later.
                upgrades_from=StorageBackends.MEMORY,
                about="guided.choice.storage",
                # Persistence backends auto-add the matching database engine.
                auto_requires=backend_database,
            ),
            OptionSpec(
                name="providers",
                mode=OptionMode.MULTI,
                choices=sorted(AIProviders.ALL),
                default=list(AIProviders.DEFAULT),
                answer_key=AnswerKeys.AI_PROVIDERS,
                about="guided.choice.provider",
            ),
            OptionSpec(
                name="rag",
                mode=OptionMode.FLAG,
                choices=["rag"],
                default=False,
                answer_key=AnswerKeys.AI_RAG,
            ),
            OptionSpec(
                name="voice",
                mode=OptionMode.FLAG,
                choices=["voice"],
                default=False,
                answer_key=AnswerKeys.AI_VOICE,
            ),
            OptionSpec(
                name="evals",
                mode=OptionMode.FLAG,
                choices=["evals"],
                default=False,
                answer_key=AnswerKeys.AI_EVALS,
            ),
            # RAG embeds out of the app's process, so it ships without
            # torch. The default: ``rag_embeds_out``.
            OptionSpec(
                name="embed_server",
                mode=OptionMode.FLAG,
                choices=["embed_server"],
                default=False,
                answer_key=AnswerKeys.AI_RAG_EMBED_SERVER,
            ),
            # The model in the app all the same, where the default is not.
            OptionSpec(
                name="embed_in_process",
                mode=OptionMode.FLAG,
                choices=["embed_in_process"],
                default=False,
                unless_key=AnswerKeys.AI_RAG_EMBED_SERVER,
            ),
        ],
        pyproject_deps=[
            "{AI_FRAMEWORK_DEPS}",  # Dynamic framework + provider deps
        ],
        template_files=[
            "app/services/ai/",
            "app/cli/ai",
            "app/components/backend/api/ai/",
        ],
        files=FileManifest(
            # The AI footprint, analytics / llm catalog / rag dashboard tabs
            # included, so add/remove and the AI-off init path all cover
            # them. Options, the framework and the backend are the extras
            # below.
            primary=[
                "app/components/backend/api/ai",
                "app/services/ai",
                "docs/services/ai",
                "app/cli/ai",
                "app/cli/ai_rendering.py",
                "app/cli/marko_terminal_renderer.py",
                "app/cli/marko_table_renderer.py",
                "app/cli/chat_completer.py",
                "app/cli/slash_commands.py",
                "app/cli/status_line.py",
                # ``app/core/formatting.py`` is NOT removed on AI-off —
                # it also backs the always-shipping API load test CLI +
                # dashboard tab (``format_relative_time``).
                "tests/api/test_ai_endpoints.py",
                "tests/api/test_ai_chat_owner.py",
                "tests/services/test_conversation_persistence.py",
                "tests/services/test_chat_attachments.py",
                "tests/services/test_chat_readings.py",
                "tests/services/test_history_budget.py",
                "tests/cli/test_ai_rendering.py",
                "tests/cli/test_conversation_memory.py",
                "tests/cli/test_chat_completer.py",
                "tests/cli/test_ai_cli_registration.py",
                "tests/cli/test_ai_provider_commands.py",
                "tests/cli/test_ai_conversations_cli.py",
                "tests/cli/test_ai_streaming_gate.py",
                "tests/cli/test_ai_session_health.py",
                "tests/cli/test_slash_commands.py",
                "tests/cli/test_status_line.py",
                "tests/services/ai",
                # Seeds the agent registry (agents, context modules, tool
                # rows) at boot. Pure AI surface.
                "app/components/backend/startup/agent_registry.py",
                "app/components/backend/startup/llm_catalog.py",
                "tests/components/test_llm_catalog_boot.py",
                "app/components/frontend/dashboard/cards/ai_card.py",
                "app/components/frontend/dashboard/modals/ai_modal.py",
            ],
            # rag/voice/evals/persistence files render empty unless their
            # option is on, so they live in `extras` (kept out of the
            # always-on add base) and are pulled into the full footprint for
            # `aegis remove ai`.
            extras={
                "ai_rag": [
                    "app/components/backend/api/rag",
                    "app/services/rag",
                    "app/cli/rag",
                    "tests/services/rag",
                    "tests/cli/test_rag_cli_registration.py",
                    # RAG-gated, so it belongs here rather than ``primary`` —
                    # otherwise the retrofit copies it even with ``ai_rag``
                    # off, rendering a dead RAG tab (issue #814). The modal's
                    # ``optional`` import of RAGTab handles its absence.
                    "app/components/frontend/dashboard/modals/rag_tab",
                    # RAG modules inside the always-copied ai tree.
                    "app/services/ai/domains/chat/rag_context.py",
                    "app/services/ai/domains/chat/knowledge.py",
                ],
                # The Overseer's AI page, only where the htmx frontend is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_ai.py",
                    "app/components/web_frontend/overseer_ai_catalog.py",
                    "app/components/web_frontend/overseer_ai_common.py",
                    "app/components/web_frontend/overseer_ai_rag.py",
                    "app/components/web_frontend/overseer_ai_voice.py",
                    "app/components/web_frontend/overseer_ai_chat.py",
                    "app/components/web_frontend/chat_surface.py",
                    "app/components/web_frontend/chat_attachments.py",
                    "app/components/web_frontend/overseer_ai_costs.py",
                    "app/components/web_frontend/overseer_ai_costs_views.py",
                    "app/components/web_frontend/chat_models.py",
                    "app/components/web_frontend/static/js/voice.js",
                    "app/components/web_frontend/static/marks/kokoro.png",
                    # A live call's rules, loaded with voice.js, and their tests.
                    "app/components/web_frontend/static/js/call-state.js",
                    "tests/js/call_state.test.js",
                    "tests/web/test_call_state.py",
                    "tests/web/test_voice_js.py",
                    "app/components/web_frontend/routes/partials/overseer_ai_chat.py",
                    "app/components/web_frontend/routes/partials/chat_surface.py",
                    "app/components/web_frontend/routes/partials/chat_cards.py",
                    "app/components/web_frontend/chat_stack_card.py",
                    "app/components/web_frontend/routes/partials/chat_pastes.py",
                    "app/components/web_frontend/templates/components/macros/chat.html",
                    "app/components/web_frontend/templates/components/chat_drawer.html",
                    "app/components/web_frontend/templates/partials/chat",
                    "app/components/web_frontend/static/js/chat.js",
                    "app/components/web_frontend/overseer_ai_agents.py",
                    "app/components/web_frontend/routes/partials/overseer_ai.py",
                    "app/components/web_frontend/routes/partials/overseer_ai_rag.py",
                    "app/components/web_frontend/templates/pages/overseer/ai",
                    "tests/web/test_overseer_ai.py",
                    "tests/web/test_overseer_ai_agents.py",
                    "tests/web/test_overseer_ai_rag.py",
                    "tests/web/test_overseer_ai_chat.py",
                    "tests/web/test_chat_cards.py",
                    "tests/web/cards.py",
                    "tests/web/test_path_card.py",
                    "tests/web/test_stack_card.py",
                    "tests/web/test_chat_surface_mounts.py",
                    "tests/web/test_overseer_ai_costs.py",
                    "app/components/web_frontend/routes/partials/chat_voices.py",
                    "app/components/web_frontend/chat_calls.py",
                    "app/components/web_frontend/routes/partials/chat_live.py",
                    "app/components/web_frontend/routes/partials/chat_live_lines.py",
                    "app/components/web_frontend/routes/partials/chat_live_relay.py",
                    "app/components/web_frontend/static/js/mic-worklet.js",
                    *EVALS_PAGES,
                    *VOICE_PAGE_TESTS,
                    *CALL_PAGE_TESTS,
                ],
                "ai_voice": [
                    "app/core/voice_settings.py",
                    "app/services/ai/models/voice",
                    "app/components/backend/startup/voice_profile.py",
                    "app/components/web_frontend/routes/partials/chat_voices.py",
                    "app/components/web_frontend/chat_calls.py",
                    "app/components/web_frontend/routes/partials/chat_live.py",
                    "app/components/web_frontend/routes/partials/chat_live_lines.py",
                    "app/components/web_frontend/routes/partials/chat_live_relay.py",
                    "app/components/web_frontend/static/js/mic-worklet.js",
                    "app/components/backend/startup/live_engine.py",
                    "app/components/web_frontend/templates/partials/chat/voices.html",
                    "app/components/web_frontend/static/marks/kokoro.png",
                    # mlx-audio's host, which Qwen3-TTS clones are said through.
                    "scripts/mlx_audio_host.py",
                    "tests/test_mlx_audio_host.py",
                    *VOICE_PAGE_TESTS,
                    *CALL_PAGE_TESTS,
                    "tests/_voice_catalog.py",
                    "tests/_voice_errors.py",
                    "tests/_voice_settings.py",
                    "tests/_realtime.py",
                    "app/components/backend/api/voice",
                    # The spoken-turn endpoints under /ai.
                    "app/components/backend/api/ai/speech.py",
                    # ``ai speak``, ``transcribe``, ``record`` and ``voice``.
                    "app/cli/ai/record.py",
                    "app/cli/ai/speech.py",
                    "app/cli/ai/voice.py",
                    "app/services/ai/domains/voice",
                    "tests/services/ai/voice",
                    "tests/api/test_voice_endpoints.py",
                    "app/components/frontend/dashboard/modals/voice_settings",
                    "tests/components/frontend/test_voice_tab.py",
                    "tests/components/frontend/test_voice_designer.py",
                ],
                # The eval harness: its domain, its tables, its tests, the
                # datasets, and the CLI and API that run and read them.
                "ai_evals": [
                    "app/services/ai/domains/evals",
                    "app/services/ai/models/evals",
                    "tests/services/ai/evals",
                    "evals",
                    "app/cli/ai/evals.py",
                    "app/components/backend/api/ai/evals.py",
                    "tests/cli/test_ai_evals_cli.py",
                    "tests/api/test_ai_evals_endpoints.py",
                    *EVALS_PAGES,
                ],
                # The path of a live call, and every test that imports it: with
                # Pydantic AI, voice and a database (``_holds_calls``).
                AI_LIVE_CALLS: [
                    "app/services/ai/domains/voice/realtime_calls.py",
                    "app/services/ai/domains/voice/session_settings.py",
                    "app/services/ai/domains/voice/gpt_live.py",
                    "app/services/ai/domains/voice/call_turns.py",
                    "app/services/ai/domains/voice/live_voice.py",
                    "app/services/ai/domains/voice/cascade",
                    "app/components/web_frontend/routes/partials/chat_live.py",
                    "app/components/web_frontend/routes/partials/chat_live_lines.py",
                    "app/components/web_frontend/routes/partials/chat_live_relay.py",
                    "tests/_cascade.py",
                    "tests/_realtime.py",
                    "tests/services/ai/voice/test_call_setup.py",
                    "tests/services/ai/voice/test_cascade_connection.py",
                    "tests/services/ai/voice/test_cascade_turns.py",
                    "tests/services/ai/voice/test_cascade_unsaid.py",
                    "tests/services/ai/voice/test_live_engines.py",
                    "tests/services/ai/voice/test_live_voice.py",
                    "tests/services/ai/voice/test_realtime_calls.py",
                    *CALL_PAGE_TESTS,
                ],
                # The LangChain branch of ``providers.py`` builds its own model
                # and agent. ``spend.recording`` stays: pricing and the ledger
                # write are both chat paths'.
                AI_PYDANTIC: [
                    "app/services/ai/domains/chat/chat_kit",
                    "tests/services/ai/chat_kit",
                    "app/services/ai/domains/llm/model_factory.py",
                    "app/services/ai/domains/llm/agents.py",
                    "app/services/ai/domains/llm/writer.py",
                    "tests/services/ai/test_lazy_openai_imports.py",
                    # A conversation's running summary rides the history
                    # builder and is written by ``writer``.
                    "app/services/ai/domains/chat/summary.py",
                    "tests/services/ai/test_conversation_summary.py",
                ],
                # What only a database backend holds: the tables and every
                # read, page and command over them. Memory ships none of it,
                # so ``ai[sqlite]`` on a memory project brings it.
                AI_PERSISTENCE: [
                    "app/models/conversation.py",
                    "app/services/ai/models/llm",
                    "app/services/ai/models/agents",
                    "app/services/ai/models/voice",
                    "app/services/ai/models/evals",
                    "app/services/ai/models/sentiment.py",
                    "app/services/ai/models/chat_card.py",
                    "app/services/ai/fixtures",
                    "app/services/ai/domains/spend",
                    "app/services/ai/domains/llm/etl",
                    "app/services/ai/domains/llm/active_model.py",
                    "app/services/ai/domains/llm/writer.py",
                    "app/services/ai/domains/llm/llm_service.py",
                    "app/services/ai/domains/llm/catalog.py",
                    "app/services/ai/domains/llm/queries.py",
                    "app/services/ai/domains/chat/chat_kit",
                    "app/services/ai/domains/chat/user_memory.py",
                    "app/services/ai/domains/chat/memory_tools.py",
                    "app/services/ai/domains/chat/memory_changes.py",
                    # What an agent may propose: memory writes, eval cases
                    # and runs (the change queue).
                    "app/services/ai/change_types.py",
                    "app/services/ai/domains/chat/pastes.py",
                    "app/services/ai/domains/chat/summary.py",
                    "app/services/ai/domains/chat/context_modules.py",
                    "app/services/ai/domains/chat/builtin_fetchers.py",
                    "app/services/ai/domains/chat/module_context.py",
                    "app/services/ai/domains/chat/sentiment.py",
                    "app/services/ai/domains/chat/queries.py",
                    "app/services/ai/domains/chat/cards.py",
                    "app/services/ai/domains/chat/path_card.py",
                    "app/services/ai/domains/chat/redraw.py",
                    "app/services/ai/queries.py",
                    "app/services/ai/domains/chat/stack_card.py",
                    "app/services/ai/domains/chat/agent_registry.py",
                    # Who runs on each local engine (Overseer > Inference).
                    "app/services/ai/domains/chat/engine_users.py",
                    "tests/services/ai/test_engine_users.py",
                    "tests/services/ai/_catalog.py",
                    "tests/services/ai/_agents.py",
                    # Seeded rows are never put back by a boot.
                    "tests/services/ai/voice/test_seeded_rows_survive_boot.py",
                    "app/services/ai/domains/voice/own_voice.py",
                    "app/services/ai/domains/voice/profiles.py",
                    "app/services/ai/domains/voice/engine_use.py",
                    "tests/services/ai/voice/test_engine_use.py",
                    # The lines a voice model is told are rows.
                    "tests/services/ai/voice/test_lines.py",
                    "app/services/ai/domains/voice/pronunciations.py",
                    "app/services/ai/domains/voice/design.py",
                    # Clips: rows a clone on Qwen3-TTS Base is spoken from.
                    "app/services/ai/domains/voice/clips.py",
                    "app/services/ai/domains/voice/tts/cloning.py",
                    "tests/services/ai/voice/test_voice_clips.py",
                    "app/services/ai/domains/voice/fitting.py",
                    "app/services/ai/domains/voice/queries.py",
                    "app/services/ai/domains/voice/live_engines.py",
                    "app/services/ai/domains/voice/realtime_calls.py",
                    "app/services/ai/domains/voice/session_settings.py",
                    "app/services/ai/domains/voice/gpt_live.py",
                    "app/services/ai/domains/voice/call_turns.py",
                    "app/services/ai/domains/voice/call_setup.py",
                    "app/services/ai/domains/voice/live_voice.py",
                    # A call on a local model, built on the call path above.
                    "app/services/ai/domains/voice/cascade",
                    "tests/services/ai/voice/test_cascade_connection.py",
                    "tests/services/ai/voice/test_cascade_turns.py",
                    "tests/services/ai/voice/test_cascade_unsaid.py",
                    "tests/_cascade.py",
                    # The knowledge base's records; Chroma itself is files.
                    "app/services/rag/models/knowledge.py",
                    "app/services/rag/knowledge.py",
                    "app/services/rag/queries.py",
                    "app/components/backend/api/rag/knowledge.py",
                    "app/components/backend/api/ai/memory.py",
                    "app/components/backend/api/ai/cards.py",
                    "app/components/backend/api/llm",
                    "app/components/backend/startup/live_engine.py",
                    "app/components/backend/startup/voice_profile.py",
                    "app/cli/agents.py",
                    "app/cli/llm.py",
                    "app/cli/llm_rendering.py",
                    "app/components/frontend/dashboard/modals/agents_tab.py",
                    "app/components/frontend/dashboard/modals/ai_analytics_tab",
                    "app/components/frontend/dashboard/modals/llm_catalog_tab",
                    "app/components/web_frontend/routes/partials/chat_cards.py",
                    "app/components/web_frontend/chat_stack_card.py",
                    "app/components/web_frontend/routes/partials/chat_pastes.py",
                    "app/components/web_frontend/routes/partials/chat_live.py",
                    "app/components/web_frontend/routes/partials/chat_live_lines.py",
                    "app/components/web_frontend/routes/partials/chat_live_relay.py",
                    "app/components/web_frontend/routes/partials/chat_voices.py",
                    "app/components/web_frontend/chat_calls.py",
                    "app/components/web_frontend/overseer_ai_costs.py",
                    "app/components/web_frontend/overseer_ai_costs_views.py",
                    *(
                        f"app/components/web_frontend/templates/pages/overseer/ai/_costs{tab}.html"
                        for tab in (
                            "",
                            "_overview",
                            "_users",
                            "_projections",
                            "_breakdown",
                            "_models",
                            "_calls",
                        )
                    ),
                    "tests/_voice_catalog.py",
                    "tests/_realtime.py",
                    "tests/cli/test_agents_cli.py",
                    "tests/cli/test_llm_cli.py",
                    "tests/cli/test_ai_costs_cli.py",
                    "tests/components/frontend/test_ai_analytics_utils.py",
                    "tests/services/ai/chat_kit",
                    "tests/services/ai/etl",
                    "tests/services/ai/test_active_model.py",
                    "tests/services/ai/test_agent_models.py",
                    "tests/services/ai/test_agent_registry.py",
                    "tests/services/ai/test_builtin_fetchers.py",
                    "tests/services/ai/test_catalog_tool.py",
                    "tests/services/ai/test_conversation_summary.py",
                    "tests/services/ai/test_card_redraw.py",
                    "tests/services/ai/test_chat_cards.py",
                    "tests/services/ai/_cards.py",
                    "tests/api/test_ai_cards.py",
                    "tests/api/test_ai_operator_gate.py",
                    "tests/services/ai/test_context_modules.py",
                    "tests/services/ai/test_llm_pricing_lookup.py",
                    "tests/services/ai/test_llm_service.py",
                    "tests/services/ai/test_model_id_display.py",
                    "tests/services/ai/test_module_context.py",
                    "tests/services/ai/test_pastes.py",
                    "tests/services/ai/test_path_card.py",
                    "tests/services/ai/test_stack_card.py",
                    "tests/services/ai/test_price_memo.py",
                    "tests/services/ai/test_sentiment.py",
                    "tests/services/ai/test_spend_queries.py",
                    "tests/services/ai/test_spend_report.py",
                    "tests/services/ai/test_usage_tracking.py",
                    "tests/services/ai/test_user_memory.py",
                    "tests/services/ai/voice/test_live_engines.py",
                    "tests/services/ai/voice/test_live_voice.py",
                    "tests/services/ai/voice/test_realtime_calls.py",
                    "tests/services/ai/voice/test_call_setup.py",
                    "tests/services/ai/voice/test_speech_costs.py",
                    "tests/services/ai/voice/test_own_voice.py",
                    "tests/services/ai/voice/test_voice_design.py",
                    "tests/services/ai/voice/test_voice_profiles.py",
                    "tests/services/rag/test_knowledge_sync.py",
                    "tests/web/test_chat_cards.py",
                    *CALL_PAGE_TESTS,
                    *VOICE_PAGE_TESTS,
                    "tests/web/test_overseer_ai_costs.py",
                    "tests/web/cards.py",
                    "tests/web/test_path_card.py",
                    "tests/web/test_stack_card.py",
                ],
            },
        ),
    ),
    "comms": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/comms, CLI group `comms`",
            cli_groups=["comms"],
            env_groups=["COMMUNICATIONS SERVICE CONFIGURATION"],
            setup_notes=["RESEND_API_KEY and TWILIO_* are optional until you send"],
            first_steps=[
                (
                    "Send a test email: "
                    "`uv run <project_slug> comms email send <address> --subject Hello`"
                )
            ],
        ),
        name="comms",
        category=PartCategory.APP,
        order=30,
        docs_path="services/comms",
        marker_path="app/services/comms",
        description="Transactional email (Resend) + SMS / voice (Twilio)",
        long_description=(
            "Email, SMS, and voice calls using industry providers: Resend "
            "for email, Twilio for SMS and voice. Both have free tiers, so "
            "you can start without a credit card."
        ),
        required_components=[ComponentNames.BACKEND],
        # Round 7 wiring: single router + dashboard card/modal.
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.comms.router",
                    symbol="router",
                    alias="comms_router",
                    prefix="/api/v1",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.comms_card",
                    symbol="CommsCard",
                    modal_id="service_comms",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.comms_modal",
                    symbol="CommsDetailDialog",
                    modal_id="service_comms",
                ),
            ],
        ),
        pyproject_deps=[
            "resend>=2.4.0,<3",
            "twilio>=9.3.7,<10",
            "email-validator==2.2.0",
        ],
        template_files=[
            "app/services/comms/",
            "app/cli/comms.py",
            "app/components/backend/api/comms/",
        ],
        files=FileManifest(
            primary=[
                "app/components/backend/api/comms",
                "app/services/comms",
                "app/cli/comms.py",
                "tests/api/test_comms_endpoints.py",
                "tests/services/comms",
                "docs/services/comms",
                # Frontend dashboard files
                "app/components/frontend/dashboard/cards/comms_card.py",
                "app/components/frontend/dashboard/modals/comms_modal",
            ],
            extras={
                # The Overseer's Comms page, only where the htmx frontend is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_comms.py",
                    "app/components/web_frontend/routes/partials/overseer_comms.py",
                    "app/components/web_frontend/templates/pages/overseer/comms",
                    "tests/web/test_overseer_comms.py",
                ],
            },
        ),
    ),
    "insights": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/insights, Insights tab on the dashboard, CLI group `insights`",
            cli_groups=["insights"],
            env_groups=["INSIGHTS SERVICE CONFIGURATION"],
            first_steps=["Collect once: `uv run <project_slug> insights collect`"],
        ),
        name="insights",
        category=PartCategory.APP,
        order=60,
        docs_path="services/insights",
        marker_path="app/services/insights",
        description="Adoption metrics across GitHub, PyPI, Plausible, Reddit",
        long_description=(
            "Automated tracking of your project's adoption across GitHub, "
            "PyPI, Plausible Analytics, and Reddit. Collects on a "
            "schedule, stores history, and visualizes growth in the "
            "dashboard."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
            ComponentNames.SCHEDULER,
        ],
        recommended_components=[ComponentNames.WORKER],
        # Round 7 wiring: insights router lives in api/insights.py (not
        # api/insights/router.py); see routing.py.jinja:34.
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.insights",
                    symbol="router",
                    alias="insights_router",
                    prefix="/api/v1",
                    # The inner router declares ``tags=["insights"]`` itself;
                    # adding it here would emit a duplicate tag on every
                    # endpoint. Keep this in sync with insights.py.jinja.
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.insights_card",
                    symbol="InsightsCard",
                    modal_id="service_insights",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.insights_modal",
                    symbol="InsightsDetailDialog",
                    modal_id="service_insights",
                ),
            ],
            # FastAPI dependency providers — moved from inline definitions
            # in shared deps.py.jinja into ``app/services/insights/deps.py``.
            deps_providers=[
                SymbolWiring(
                    module="app.services.insights.deps",
                    symbol="get_insight_service",
                ),
                SymbolWiring(
                    module="app.services.insights.deps",
                    symbol="get_collector_service",
                ),
                SymbolWiring(
                    module="app.services.insights.deps",
                    symbol="get_query_service",
                ),
            ],
        ),
        # R4-A: migrations declared on the spec. The insights spec is
        # context-aware — at generation time it rebuilds itself with the
        # per-user variant if ``insights_per_user`` is on.
        migrations=[INSIGHTS_MIGRATION],
        # Bracket-syntax options: insights[sources..., per_user]
        # e.g. insights[github,pypi,plausible,reddit,per_user]
        options=[
            OptionSpec(
                name="sources",
                mode=OptionMode.MULTI,
                choices=["github", "pypi", "plausible", "reddit"],
                default=["github", "pypi"],
            ),
            OptionSpec(
                name="per_user",
                mode=OptionMode.FLAG,
                choices=["per_user"],
                default=False,
                # NB: ``auto_requires`` here would only let us add
                # COMPONENTS (the resolver validates each returned
                # string as a component name). We need to require the
                # ``auth`` SERVICE, which ``service_resolver.per_user_rule``
                # does: it sees every selected service.
            ),
        ],
        pyproject_deps=[
            "httpx>=0.27.0,<0.29",  # HTTP client for API collectors
        ],
        template_files=[
            "app/services/insights/",
            "app/cli/insights.py",
            "app/components/backend/api/insights/",
            "app/core/graphql.py",
        ],
        files=FileManifest(
            # Mirrors cleanup_components() lines 654-683 (insights NOT enabled).
            primary=[
                "app/services/insights",
                "app/components/backend/api/insights.py",
                "app/cli/insights.py",
                "tests/services/test_insight_service.py",
                "tests/services/test_insights_jobs.py",
                "tests/services/test_query_service.py",
                "tests/services/test_collector_service.py",
                "tests/services/test_collector_pypi.py",
                "tests/services/test_collector_plausible.py",
                "tests/services/test_collector_reddit.py",
                # Goal service tests — also removed on the auth-off path;
                # double-removal is fine (apply_cleanup_path is idempotent).
                "tests/services/test_goal_service.py",
                "tests/api/test_insights_endpoints.py",
                "tests/test_bulk_response.py",
                "tests/test_cache_integration.py",
                "app/components/frontend/dashboard/cards/insights_card.py",
                "app/components/frontend/dashboard/modals/insights_modal",
                # A GraphQL client nothing reads yet, meant for GitHub's API
                # (its collectors' source): no stack without insights wants it.
                "app/core/graphql.py",
                "tests/core/test_graphql_client.py",
            ],
            extras={
                # The GitHub source: its collectors read through
                # ``app/core/github.py``, which a stack without it lacks.
                "insights_github": [
                    "app/services/insights/adapters/collectors/github_events.py",
                    "app/services/insights/adapters/collectors/github_stars.py",
                    "app/services/insights/adapters/collectors/github_traffic.py",
                    "tests/services/test_insights_collectors.py",
                    "tests/services/test_collector_github_events.py",
                    "tests/services/test_collector_github_stars.py",
                    "tests/services/test_collector_github_traffic.py",
                ],
            },
        ),
    ),
    "payment": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/payment, checkout pages under /payment, CLI group `payment`",
            cli_groups=["payment"],
            env_groups=["PAYMENT SERVICE CONFIGURATION"],
            setup_notes=["Stripe keys are required before any charge succeeds"],
            first_steps=["Run a sandbox checkout from /payment"],
        ),
        name="payment",
        category=PartCategory.APP,
        order=70,
        docs_path="services/payment",
        marker_path="app/services/payment",
        description="Stripe checkout, subscriptions, refunds, disputes",
        long_description=(
            "Payment processing with Stripe: checkout sessions, "
            "subscriptions, webhooks, and refunds. Stripe's test mode "
            "needs no credit card, so you can build the full flow before "
            "going live."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
        ],
        recommended_components=[ComponentNames.WORKER],
        # Bracket-syntax options: payment[stripe]
        options=[
            OptionSpec(
                name="provider",
                mode=OptionMode.SINGLE,
                choices=list(PaymentProviders.ALL),
                default=PaymentProviders.DEFAULT,
                answer_key=AnswerKeys.PAYMENT_PROVIDER,
            ),
        ],
        # Round 7 wiring: 2 routers (API + pages) + dashboard card/modal.
        # Mirrors routing.py.jinja:36-38 + 80-83.
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.payment.router",
                    symbol="router",
                    alias="payment_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.payment.pages",
                    symbol="router",
                    alias="payment_pages_router",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.payment_card",
                    symbol="PaymentCard",
                    modal_id="service_payment",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.payment_modal",
                    symbol="PaymentDetailDialog",
                    modal_id="service_payment",
                ),
            ],
            # FastAPI dependency providers — moved from inline definitions
            # in shared deps.py.jinja into ``app/services/payment/deps.py``.
            deps_providers=[
                SymbolWiring(
                    module="app.services.payment.deps",
                    symbol="get_payment_service",
                ),
            ],
        ),
        # R4-A: migrations declared on the spec.
        migrations=[
            PAYMENT_MIGRATION,
            PAYMENT_AUTH_LINK_MIGRATION,
            PAYMENT_EVERY_PLAN_MIGRATION,
        ],
        pyproject_deps=[
            "alembic==1.16.5",
            "stripe>=11.0.0,<16",
        ],
        template_files=[
            "app/services/payment/",
            "app/cli/payment.py",
            "app/cli/payment_views.py",
            "app/cli/payment_e2e.py",
            "app/components/backend/api/payment/",
        ],
        files=FileManifest(
            primary=[
                "app/components/backend/api/payment",
                "app/services/payment",
                "app/cli/payment.py",
                "app/cli/payment_views.py",
                "app/cli/payment_e2e.py",
                "tests/_payment.py",
                "tests/services/test_payment_service.py",
                "tests/services/test_payment_models.py",
                "tests/services/test_payment_catalog.py",
                "tests/services/test_payment_webhook_forwarder.py",
                "tests/cli/test_payment_trigger.py",
                "tests/api/test_payment_endpoints.py",
                # Backend lifecycle hooks (auto-forward stripe-cli webhooks in dev)
                "app/components/backend/startup/payment_webhook_forwarder.py",
                "app/components/backend/shutdown/payment_webhook_forwarder.py",
                # Frontend dashboard files
                "app/components/frontend/dashboard/cards/payment_card.py",
                "app/components/frontend/dashboard/modals/payment_modal",
            ],
            extras={
                # The Overseer's Payment page, only where the htmx frontend
                # is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_payment.py",
                    "app/components/web_frontend/routes/partials/overseer_payment.py",
                    "app/components/web_frontend/templates/pages/overseer/payment",
                    "tests/web/test_overseer_payment.py",
                ],
            },
        ),
    ),
    "blog": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/blog, posts at /api/v1/blog/posts, CLI group `blog`",
            cli_groups=["blog"],
            first_steps=[
                "Import Markdown posts: `uv run <project_slug> blog import <path>`"
            ],
        ),
        name="blog",
        category=PartCategory.APP,
        order=90,
        docs_path="services/blog",
        marker_path="app/services/blog",
        description="Markdown publishing with drafts, tags, and an Overseer editor",
        long_description=(
            "First-party Markdown publishing with database-backed posts, "
            "tags, drafts, and an editor UI in the dashboard. Import and "
            "export posts as plain Markdown with frontmatter."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
        ],
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.blog.router",
                    symbol="router",
                    alias="blog_router",
                    prefix="/api/v1",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.blog_card",
                    symbol="BlogCard",
                    modal_id="service_blog",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.blog_modal",
                    symbol="BlogDetailDialog",
                    modal_id="service_blog",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.blog.deps",
                    symbol="get_blog_service",
                ),
            ],
        ),
        migrations=[BLOG_MIGRATION],
        pyproject_deps=[
            "alembic==1.16.5",
            # (python-multipart, once here for the /import UploadFile
            # endpoint, is core now - the pastebox ships it.)
            # YAML-frontmatter parser used by the export/import pipeline
            # (see app/services/blog/domains/transfer/formats.py).
            "python-frontmatter>=1.1.0,<2",
        ],
        template_files=[
            "app/services/blog/",
            "app/components/backend/api/blog/",
        ],
        files=FileManifest(
            primary=[
                "app/components/backend/api/blog",
                "app/services/blog",
                "app/cli/blog.py",
                "app/cli/blog_shared.py",
                "app/cli/blog_posts.py",
                "app/cli/blog_tags.py",
                "app/cli/blog_transfer.py",
                "tests/services/test_blog_service.py",
                "tests/cli/test_blog_transfer.py",
                "tests/services/test_blog_serialization.py",
                "tests/services/test_blog_list_queries.py",
                "tests/api/test_blog_endpoints.py",
                "app/components/frontend/dashboard/cards/blog_card.py",
                "app/components/frontend/dashboard/modals/blog_modal",
            ],
            extras={
                # The Overseer's Blog page, only where the htmx frontend is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_blog.py",
                    "app/components/web_frontend/routes/partials/overseer_blog.py",
                    "app/components/web_frontend/templates/pages/overseer/blog",
                    "tests/web/test_overseer_blog.py",
                ],
            },
        ),
    ),
    "finance": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/finance, Finance tab on the dashboard, CLI group `finance`",
            cli_groups=["finance"],
            env_groups=["FINANCE SERVICE CONFIGURATION"],
            setup_notes=[
                "Plaid and SnapTrade keys are optional; file import works without them"
            ],
            first_steps=[
                "Import a CSV or OFX file: `uv run <project_slug> finance import <file>`",
                "Open the Finance tab to see net worth and recurring spend",
            ],
        ),
        name="finance",
        category=PartCategory.APP,
        order=80,
        options=[
            OptionSpec(
                name="providers",
                mode=OptionMode.MULTI,
                choices=["plaid", "snaptrade"],
                default=["plaid", "snaptrade"],
            ),
        ],
        docs_path="services/finance",
        marker_path="app/services/finance",
        description="Personal finance aggregation (accounts, transactions, net worth, import)",
        experimental=True,
        long_description=(
            "Aggregates bank, credit-card, and brokerage accounts, imports "
            "Quicken/OFX/CSV files, tracks net worth over time, and surfaces "
            "recurring-spend insights. Connectivity ships behind provider "
            "flags (Plaid, SnapTrade); file import and manual accounts work "
            "with no third-party service. With the auth service, each user "
            "owns their own finances; without it, finance is single-user."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
            ComponentNames.SCHEDULER,
        ],
        recommended_components=[ComponentNames.WORKER],
        # Auth is integrated-when-present (owner FK via finance_auth_link),
        # not required — mirrors payment_customer.user_id. Keeping it optional
        # lets the guided/interactive flows select finance without forcing a
        # service-to-service dependency they don't resolve.
        # FIN-11 adds the backend router + DI provider; FIN-18 adds the
        # dashboard card (net-worth headline) + modal (Accounts / Transactions).
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.finance.router",
                    symbol="router",
                    alias="finance_router",
                    prefix="/api/v1",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.finance_card",
                    symbol="FinanceCard",
                    modal_id="service_finance",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.finance_modal",
                    symbol="FinanceDetailDialog",
                    modal_id="service_finance",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.finance.deps",
                    symbol="get_finance_service",
                ),
            ],
        ),
        migrations=[
            FINANCE_MIGRATION,
            FINANCE_AUTH_LINK_MIGRATION,
            CHANGE_QUEUE_MIGRATION,
        ],
        # Alembic is installed via the shared migration gate in
        # pyproject.toml.jinja; provider deps (plaid/...) land with their
        # tickets. ``ofxtools`` backs the OFX/QFX importer, which every
        # finance stack ships. ``aegis add-service finance`` bootstraps
        # alembic itself, so no alembic pin is needed here.
        pyproject_deps=["ofxtools>=0.9.5,<2"],
        template_files=[
            "app/services/finance/",
            "app/components/backend/api/finance/",
            "app/components/backend/startup/finance_webhook_tunnel.py",
            "app/components/backend/shutdown/finance_webhook_tunnel.py",
            "app/components/backend/middleware/tunnel_guard.py",
            "app/components/frontend/dashboard/cards/finance_card.py",
            "app/components/frontend/dashboard/modals/finance_modal",
            "app/components/frontend/dashboard/modals/finance_attention_tab.py",
            "app/components/frontend/dashboard/modals/finance_categories_tab.py",
            "app/components/frontend/dashboard/modals/finance_payees_tab.py",
            "app/components/frontend/dashboard/modals/finance_payees_dialogs.py",
            "app/components/frontend/dashboard/modals/finance_recurring_tab",
            "app/components/frontend/dashboard/modals/finance_settings_tab.py",
            "app/cli/finance.py",
            "app/cli/finance_options.py",
            "app/cli/finance_snaptrade.py",
        ],
        files=FileManifest(
            primary=[
                "app/services/finance",
                "app/components/backend/api/finance",
                "app/components/frontend/dashboard/cards/finance_card.py",
                "app/components/frontend/dashboard/modals/finance_modal",
                "app/components/frontend/dashboard/modals/finance_attention_tab.py",
                "app/components/frontend/dashboard/modals/finance_categories_tab.py",
                "app/components/frontend/dashboard/modals/finance_payees_tab.py",
                "app/components/frontend/dashboard/modals/finance_payees_dialogs.py",
                "app/components/frontend/dashboard/modals/finance_recurring_tab",
                "app/components/frontend/dashboard/modals/finance_settings_tab.py",
                "app/cli/finance.py",
                "app/cli/finance_options.py",
                "app/cli/finance_snaptrade.py",
                "tests/services/test_finance_models.py",
                "tests/services/test_finance_clock.py",
                "tests/services/_finance_factories.py",
                "tests/services/test_finance_service.py",
                "tests/services/test_finance_analyst.py",
                "tests/services/test_finance_analyst_run.py",
                "tests/services/test_finance_currency_cache.py",
                "tests/services/test_finance_demo_seed.py",
                "tests/services/test_finance_import.py",
                "tests/services/test_finance_reconcile.py",
                "tests/services/test_finance_investments.py",
                "tests/services/test_finance_insights.py",
                "tests/services/test_finance_plaid.py",
                "tests/services/test_finance_snaptrade.py",
                "tests/services/test_finance_transfers.py",
                "tests/services/test_finance_webhook_tunnel.py",
                "tests/services/finance",
                "tests/api/test_finance_endpoints.py",
                "tests/api/test_finance_analyst_endpoints.py",
                "tests/cli/test_finance_cli.py",
                "tests/components/frontend/test_finance_connect_menu.py",
                "tests/components/frontend/test_finance_balances.py",
                "tests/components/frontend/test_finance_panel_lifecycle.py",
                "tests/components/frontend/test_register_rows.py",
                "tests/services/test_finance_recurring_curation.py",
                "tests/services/test_finance_quicken_curation.py",
                "tests/services/test_finance_bill_account.py",
                "tests/services/test_finance_bill_editing.py",
                "tests/services/test_finance_budget.py",
                "tests/services/test_finance_query_batching.py",
                "tests/services/test_finance_pause.py",
                "tests/services/test_finance_attach.py",
                "tests/services/test_finance_investment_import.py",
                "tests/services/test_finance_goals.py",
                "tests/services/test_finance_properties.py",
                "tests/services/test_finance_valuation_history.py",
                "tests/services/test_finance_series_parsing.py",
                "tests/components/frontend/test_property_details_ui.py",
                "tests/components/frontend/test_stat_details.py",
                "tests/components/frontend/test_budget_panel_render.py",
                "tests/services/test_finance_pending_changes.py",
                "tests/components/frontend/_payloads.py",
                "tests/services/test_finance_envelopes.py",
                "tests/services/test_finance_tags.py",
                "tests/services/test_finance_delete.py",
                "tests/components/frontend/test_goals_tab.py",
                "tests/components/frontend/test_transaction_tags_ui.py",
                "tests/services/test_finance_cadences.py",
                "tests/services/test_finance_budget_suggestions.py",
                "tests/services/test_finance_categorize.py",
                "tests/services/test_finance_category_owner_scope.py",
                "tests/services/test_finance_declare_recurring.py",
                "tests/services/test_finance_detection_gates.py",
                "tests/services/test_finance_payee_aliases.py",
                "tests/services/test_finance_payee_groups.py",
                "tests/services/test_finance_payee_naming.py",
                "tests/services/test_finance_payees.py",
                "tests/services/test_finance_module_layout.py",
                "tests/services/test_finance_projection_filter.py",
                "tests/services/test_finance_schedule.py",
                "tests/services/test_finance_reference_seed.py",
                "tests/services/test_finance_asof_today.py",
                "tests/services/test_finance_projection_horizon.py",
                "tests/services/test_finance_budget_carry_forward.py",
                "tests/services/test_finance_stat_details_filter.py",
                "tests/services/test_finance_projection_overdue.py",
                "tests/services/test_finance_search.py",
                "tests/services/test_finance_stream_regimes.py",
                "tests/services/test_finance_stream_amount.py",
                "tests/services/test_merchant_icon.py",
                "tests/components/frontend/test_account_filter_allows.py",
                "tests/components/frontend/test_form_date_field.py",
                "tests/components/frontend/test_global_account_filter.py",
                "tests/components/frontend/test_bills_default_sort.py",
                "tests/components/frontend/test_bills_pause_ui.py",
                "tests/components/frontend/test_budget_grid.py",
                "tests/components/frontend/test_budget_outlook.py",
                "tests/components/frontend/test_diverging_line.py",
                "tests/components/frontend/test_projection_layout.py",
                "tests/components/frontend/test_category_picker_create.py",
                "tests/components/frontend/test_finance_view_state.py",
                "app/components/frontend/state/finance_view_state.py",
                "tests/components/frontend/test_import_preview_body.py",
                "tests/components/frontend/test_pending_changes_section.py",
                "tests/components/frontend/test_payees_tab.py",
                "tests/components/frontend/test_register_columns.py",
                "tests/components/frontend/test_register_header.py",
                "app/components/backend/startup/finance_webhook_tunnel.py",
                "app/components/backend/shutdown/finance_webhook_tunnel.py",
                "app/components/backend/middleware/tunnel_guard.py",
                "tests/components/test_tunnel_guard.py",
                "tests/services/test_finance_splits.py",
                "tests/services/test_finance_subjects.py",
                "tests/api/test_finance_split_endpoints.py",
                "tests/api/test_finance_rows_by_owner.py",
                "tests/services/test_finance_rows_by_owner.py",
                "tests/components/frontend/test_finance_splits_ui.py",
            ],
        ),
    ),
    "documents": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/documents, Documents tab on the dashboard",
            first_steps=["Upload a PDF and watch it get OCR'd and paged"],
        ),
        name="documents",
        category=PartCategory.DATA,
        order=40,
        docs_path="services/documents",
        marker_path="app/services/documents",
        description="Content-addressed document store, deduped, with page-addressed extraction",
        long_description=(
            "Durable storage for the paper an application accumulates: "
            "scans, statements, letters, forms. Bytes are addressed by "
            "their own content hash, so the same file uploaded twice is "
            "one document and one object, and moving to a bucket later "
            "is a copy rather than a migration. What a document means "
            "(a case, a deadline, an obligation) belongs to whatever "
            "consumes it."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
        ],
        # A bucket is where the paper should live in production, but a
        # filesystem is enough to start; never force MinIO-shaped infra.
        recommended_components=[ComponentNames.STORAGE],
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.documents.router",
                    symbol="router",
                    alias="documents_router",
                    prefix="/api/v1",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.documents_card",
                    symbol="DocumentsCard",
                    modal_id="service_documents",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.documents_modal",
                    symbol="DocumentsDetailDialog",
                    modal_id="service_documents",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.documents.deps",
                    symbol="get_document_service",
                ),
            ],
        ),
        migrations=[DOCUMENTS_MIGRATION],
        pyproject_deps=[
            "alembic==1.16.5",
            # PDFium: the text layer and page rendering behind extraction.
            "pypdfium2>=5.0,<6",
        ],
        template_files=[
            "app/services/documents/",
            "app/services/mail/",
            "app/components/backend/api/documents/",
        ],
        files=FileManifest(
            primary=[
                "app/components/backend/api/documents",
                "app/services/documents",
                "tests/services/test_documents_service.py",
                "tests/services/test_document_extraction.py",
                "tests/api/test_documents_endpoints.py",
                "tests/api/test_document_pages.py",
                "tests/_pdf.py",
                "tests/services/test_extraction_dispatch.py",
                # Mail, part of documents: a dropped file or an IMAP pull
                # read into documents, and what each message became.
                "app/services/mail",
                "tests/services/test_mail_parse.py",
                "tests/services/test_mail_ingest.py",
                "tests/services/test_mail_models.py",
                "tests/services/test_mail_jobs.py",
                "tests/services/test_mail_pull.py",
                "tests/services/test_mail_arrivals.py",
                "tests/services/test_mail_ai_tools.py",
                "tests/_mbox.py",
                "tests/components/frontend/test_documents_ui.py",
                "app/components/frontend/dashboard/cards/documents_card.py",
                "app/components/frontend/dashboard/modals/documents_modal.py",
                "app/components/frontend/dashboard/modals/documents_detail_pane.py",
                "app/components/frontend/dashboard/modals/documents_actions.py",
                "app/components/frontend/dashboard/modals/documents_pages.py",
                "app/services/documents/domains/extraction/jobs.py",
                "app/components/frontend/dashboard/modals/documents_activity.py",
                "app/services/documents/domains/extraction/dispatch.py",
                "tests/components/frontend/test_follow_job.py",
            ],
            extras={
                # The Overseer's Documents page, only where the htmx
                # frontend is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_documents.py",
                    "app/components/web_frontend/routes/partials/overseer_documents.py",
                    "app/components/web_frontend/templates/pages/overseer/documents",
                    "tests/web/test_overseer_documents.py",
                    "tests/web/test_overseer_mail.py",
                ],
            },
        ),
    ),
    "research": ServiceSpec(
        readme=ReadmeWiring(
            reach=(
                "/api/v1/research, the `research` CLI, the research_search, "
                "research_thread and research_history tools"
            ),
            cli_groups=["research"],
            first_steps=[
                "Install a source (aegis-stack-hackernews), add a watch, refresh it"
            ],
        ),
        name="research",
        category=PartCategory.AI,
        order=50,
        docs_path="services/research",
        marker_path="app/services/research",
        description="Outside posts and threads, collected by saved searches",
        long_description=(
            "What other people published elsewhere (a story, a thread, a "
            "blog post, the comments under them), collected by saved "
            "searches (watches) into one store, refreshed nightly, and read "
            "by agents, MCP clients, the API and the CLI. Sources are "
            "plugins (Hacker News is the first); storing, refreshing and "
            "reading what they find is the same for every source."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
        ],
        # Without a scheduler a watch refreshes only when asked to.
        recommended_components=[ComponentNames.SCHEDULER],
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.research.router",
                    symbol="router",
                    alias="research_router",
                    prefix="/api/v1",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.research.deps",
                    symbol="get_research_service",
                ),
            ],
        ),
        migrations=[RESEARCH_MIGRATION],
        pyproject_deps=["alembic==1.16.5"],
        template_files=[
            "app/services/research/",
            "app/components/backend/api/research/",
        ],
        files=FileManifest(
            primary=[
                "app/services/research",
                "app/components/backend/api/research",
                "app/cli/research.py",
                "tests/services/test_research_service.py",
                "tests/api/test_research_endpoints.py",
                "tests/_research.py",
            ],
        ),
    ),
    "tracker": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/tracker and the `tracker` CLI",
            cli_groups=["tracker"],
            env_groups=["TRACKER SERVICE CONFIGURATION"],
            first_steps=[
                "Set TRACKER_GITHUB_TOKEN, then `uv run <project_slug> tracker add owner/repo` and `uv run <project_slug> tracker sync`"
            ],
        ),
        name="tracker",
        category=PartCategory.APP,
        order=65,
        docs_path="services/tracker",
        marker_path="app/services/tracker",
        description="GitHub milestones and issues, kept in the app's own tables",
        long_description=(
            "Work tracked elsewhere, kept in one shape: each GitHub repo's "
            "milestones, issues and pull requests, read again every 15 "
            "minutes and only for what changed, so the app reads its own "
            "tables and never waits on GitHub. A repo is read with a "
            "connected GitHub account or a pasted token."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
        ],
        # Without a scheduler a source syncs only when asked to; without
        # secrets the token is in .env, and no account can be connected.
        recommended_components=[ComponentNames.SCHEDULER, ComponentNames.SECRETS],
        # Bracket-syntax options: tracker[github]. No answer is kept while
        # there is one: a second provider brings the answer its files are
        # gated by.
        options=[
            OptionSpec(
                name="providers",
                mode=OptionMode.MULTI,
                choices=["github"],
                default=["github"],
            ),
        ],
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.tracker.router",
                    symbol="router",
                    alias="tracker_router",
                    prefix="/api/v1",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.tracker.deps",
                    symbol="get_tracker_service",
                ),
            ],
        ),
        # The queue its changes wait on, shared with ai and finance.
        migrations=[TRACKER_MIGRATION, CHANGE_QUEUE_MIGRATION],
        pyproject_deps=["alembic==1.16.5"],
        template_files=[
            "app/services/tracker/",
            "app/components/backend/api/tracker/",
        ],
        files=FileManifest(
            primary=[
                "app/services/tracker",
                "app/components/backend/api/tracker",
                "app/cli/tracker.py",
                "tests/services/test_tracker_service.py",
                "tests/services/test_tracker_changes.py",
                "tests/services/test_tracker_tool.py",
                "tests/services/test_tracker_sync.py",
                "tests/api/test_tracker_endpoints.py",
                "tests/cli/test_tracker_cli.py",
                "tests/_tracker.py",
            ],
            extras={
                # The Overseer's Tracker page, only where the htmx frontend is.
                "include_htmx": [
                    "app/components/web_frontend/overseer_tracker.py",
                    "app/components/web_frontend/routes/partials/overseer_tracker.py",
                    "app/components/web_frontend/templates/pages/overseer/tracker",
                    "tests/web/test_overseer_tracker.py",
                ],
            },
        ),
    ),
    "meetings": ServiceSpec(
        readme=ReadmeWiring(
            reach="/api/v1/meetings and the `meetings` CLI",
            cli_groups=["meetings"],
            first_steps=[
                "Send the bot into a call: `uv run <project_slug> meetings join <meeting link>`"
            ],
        ),
        name="meetings",
        experimental=True,
        category=PartCategory.AI,
        order=55,
        docs_path="services/meetings",
        marker_path="app/services/meetings",
        description="A bot that joins Google Meet as its own agent: transcript, notes, threads, people, what keeps coming up, joined from its calendar",
        long_description=(
            "A bot that joins a Google Meet, Teams or Zoom call as a visible, "
            "announced participant, and keeps who was there and what each "
            "of them said. The calls it is asked to join, their "
            "participants and the transcript are this service's; the "
            "browser component runs the browser it joins through."
        ),
        required_components=[
            ComponentNames.BACKEND,
            ComponentNames.DATABASE,
            ComponentNames.BROWSER,
            ComponentNames.RUNNER,
        ],
        # Keeps the bot's Google sign-in; without it the bot joins as a guest.
        recommended_components=[ComponentNames.SECRETS],
        wiring=PluginWiring(
            routers=[
                RouterWiring(
                    module="app.components.backend.api.meetings.search",
                    symbol="admin_router",
                    alias="meetings_search_admin_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.search",
                    symbol="router",
                    alias="meetings_search_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.moments",
                    symbol="admin_router",
                    alias="meetings_moments_admin_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.moments",
                    symbol="router",
                    alias="meetings_moments_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.series",
                    symbol="admin_router",
                    alias="meetings_series_admin_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.series",
                    symbol="router",
                    alias="meetings_series_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.people",
                    symbol="admin_router",
                    alias="meetings_people_admin_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.people",
                    symbol="router",
                    alias="meetings_people_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.admin",
                    symbol="router",
                    alias="meetings_admin_router",
                    prefix="/api/v1",
                ),
                RouterWiring(
                    module="app.components.backend.api.meetings.router",
                    symbol="router",
                    alias="meetings_router",
                    prefix="/api/v1",
                ),
            ],
            dashboard_cards=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.cards.meetings_card",
                    symbol="MeetingsCard",
                    modal_id="service_meetings",
                ),
            ],
            dashboard_modals=[
                FrontendWidgetWiring(
                    module="app.components.frontend.dashboard.modals.meetings_modal",
                    symbol="MeetingsDetailDialog",
                    modal_id="service_meetings",
                ),
            ],
            deps_providers=[
                SymbolWiring(
                    module="app.services.meetings.deps",
                    symbol="get_meetings_service",
                ),
            ],
        ),
        migrations=[MEETINGS_MIGRATION],
        # The envoys' calendars: Google's iCal feed, recurring meetings
        # expanded into their instances.
        pyproject_deps=[
            "alembic==1.16.5",
            "icalendar>=6.1,<8",
            "recurring-ical-events>=3.8,<4",
        ],
        template_files=[
            "app/services/meetings/",
            "app/components/backend/api/meetings/",
        ],
        files=FileManifest(
            primary=[
                "app/services/meetings",
                "app/components/backend/api/meetings",
                "app/components/backend/startup/meetings_recovery.py",
                "app/components/backend/shutdown/meetings_recovery.py",
                "app/cli/meetings.py",
                "tests/cli/test_meetings_cli.py",
                "tests/services/test_meetings_service.py",
                "tests/services/test_meetings_kept.py",
                "tests/services/test_meetings_bot.py",
                "tests/services/test_meet_page.py",
                "tests/services/test_meetings_changes.py",
                "tests/services/test_meetings_card.py",
                "tests/services/test_meetings_tile.py",
                "tests/services/test_meetings_login.py",
                "tests/services/test_meetings_notes.py",
                "tests/services/test_meetings_audio.py",
                "tests/services/test_meetings_people.py",
                "tests/services/test_meetings_guides.py",
                "tests/services/test_meetings_series.py",
                "tests/services/test_meetings_series_themes.py",
                "tests/api/test_meetings_series_endpoints.py",
                "tests/components/frontend/test_meetings_series_ui.py",
                "app/components/frontend/dashboard/modals/meetings_series_tab.py",
                "tests/services/test_meetings_agents.py",
                "tests/services/test_meetings_threads.py",
                "tests/services/test_meetings_threads_notes.py",
                "tests/components/frontend/test_meetings_threads_ui.py",
                "app/components/frontend/dashboard/modals/meetings_threads.py",
                "tests/services/test_meetings_accounts.py",
                "tests/services/test_meetings_calendar.py",
                "tests/services/test_meetings_calendar_owners.py",
                "tests/api/test_meetings_agents_endpoints.py",
                "tests/components/frontend/test_meetings_agents_ui.py",
                "tests/components/frontend/test_meetings_calendar_ui.py",
                "app/components/frontend/dashboard/modals/meetings_agents_tab.py",
                "app/components/frontend/dashboard/modals/meetings_owners.py",
                "app/components/frontend/dashboard/modals/meetings_agent_card.py",
                "app/components/frontend/dashboard/modals/meetings_calendar_tab.py",
                "tests/api/test_meetings_people_endpoints.py",
                "tests/components/frontend/test_meetings_ui.py",
                "app/components/frontend/dashboard/cards/meetings_card.py",
                "app/components/frontend/dashboard/modals/meetings_modal.py",
                "app/components/frontend/dashboard/modals/meetings_follow.py",
                "app/components/frontend/dashboard/modals/meetings_record.py",
                "app/components/frontend/dashboard/modals/meetings_people_tab.py",
                "app/components/frontend/dashboard/modals/meetings_search_tab.py",
                "tests/services/test_meetings_search.py",
                "tests/services/test_meetings_tool.py",
                "tests/services/test_meetings_pages.py",
                "tests/services/test_meetings_page_turns.py",
                "tests/services/test_meetings_pages_tool.py",
                "tests/api/test_meetings_pages_endpoints.py",
                "app/cli/meeting_pages.py",
                "tests/cli/test_meeting_pages_cli.py",
                "tests/api/test_meetings_search_endpoints.py",
                "tests/components/frontend/test_meetings_search_ui.py",
                "tests/api/test_meetings_endpoints.py",
                "tests/_meetings.py",
                # What a call throws up, and what is done with it.
                "tests/services/test_meetings_moments.py",
                "tests/services/test_meetings_detectors.py",
                "tests/services/test_meetings_questions.py",
                "tests/services/test_meetings_actions.py",
                "tests/services/test_meetings_ask_illiana.py",
                "tests/services/test_meetings_heard.py",
                "tests/services/test_meetings_answers.py",
                "tests/services/test_meetings_transcript.py",
                "tests/api/test_meetings_moments_endpoints.py",
                "tests/components/frontend/test_meetings_moments_ui.py",
                "app/components/frontend/dashboard/modals/meetings_moments.py",
            ],
            extras={
                # The Meetings page and Overseer's, only where the htmx
                # frontend is.
                "include_htmx": [
                    "app/components/web_frontend/routes/meetings.py",
                    "app/components/web_frontend/templates/pages/meetings",
                    "app/components/web_frontend/overseer_meetings.py",
                    "app/components/web_frontend/routes/partials/overseer_meetings.py",
                    "app/components/web_frontend/templates/pages/overseer/meetings",
                    "tests/web/test_meetings_page.py",
                    "tests/web/test_overseer_meetings.py",
                    "tests/web/test_overseer_meeting_people.py",
                    "tests/web/test_overseer_meeting_series.py",
                    "tests/web/test_overseer_meeting_threads.py",
                    "app/components/web_frontend/meeting_agents.py",
                    "app/components/web_frontend/meeting_calendar.py",
                    "app/components/web_frontend/meeting_status.py",
                    "tests/web/test_overseer_meeting_agents.py",
                    "tests/web/test_overseer_meeting_owners.py",
                    "tests/web/test_overseer_meeting_calendar.py",
                    "app/components/web_frontend/overseer_meeting_search.py",
                    "tests/web/test_overseer_meeting_search.py",
                    "tests/web/test_overseer_meeting_moments.py",
                    "app/components/web_frontend/meeting_pages.py",
                    "tests/web/test_overseer_meeting_pages.py",
                    *_MEETINGS_TRACKED_PAGE,
                ],
                # What was said, proposed where work is tracked.
                "include_tracker": [
                    "app/services/meetings/change_types.py",
                    "app/services/meetings/domains/tracked",
                    "app/components/backend/api/meetings/tracked.py",
                    "app/cli/meeting_tracked.py",
                    *_MEETINGS_TRACKED_PAGE,
                    "tests/_meetings_tracked.py",
                    "tests/services/test_meetings_tracked.py",
                    "tests/api/test_meetings_tracked_endpoints.py",
                    "tests/cli/test_meeting_tracked_cli.py",
                ],
                # The bot's own queue, where the stack has a worker: a call
                # outlives any webserver restart.
                "include_worker": [
                    "app/components/worker/queues/meetings.py",
                    "app/components/worker/queues/meetings_dramatiq.py",
                    "app/components/worker/queues/meetings_taskiq.py",
                ],
            },
        ),
    ),
}

# Every service's selection flag: whether ANY business service is in a stack
# (the dashboard's ServicesCard) is asked of this, derived from the registry
# so a new service cannot be left out.
SERVICE_ANSWER_KEYS: tuple[str, ...] = tuple(f"include_{name}" for name in SERVICES)


# The order the CLI lists and offers services in, by category: the app's
# first, so auth (whose setup asks about the database) comes first; every
# category a part can declare, so a plugin's own is never left out.
SERVICE_GROUPS: tuple[PartCategory, ...] = (
    PartCategory.APP,
    PartCategory.AI,
    PartCategory.DATA,
    PartCategory.COMPUTE,
    PartCategory.PLATFORM,
    PartCategory.STACK,
)


def services_in(category: PartCategory) -> dict[str, ServiceSpec]:
    """The services of ``category``, in registry order."""
    return {name: spec for name, spec in SERVICES.items() if spec.category is category}


def group_header_key(category: PartCategory) -> str:
    """The translation key of the header services of ``category`` list under."""
    return f"services.category_{category.value}"


def get_service_dependencies(service_name: str) -> list[str]:
    """
    Get all required components for a service.

    Args:
        service_name: Name of the service

    Returns:
        List of component names required by this service
    """
    if service_name not in SERVICES:
        return []

    service = SERVICES[service_name]
    return service.required_components.copy()
