"""
Constants for Aegis Stack CLI.

This module centralizes magic strings and configuration keys used throughout
the CLI to improve maintainability and reduce duplication.
"""

# Published documentation site (mkdocs ``site_url``). Joined with each
# spec's ``docs_path`` to build the terminal hyperlinks in the guided setup.
DOCS_BASE_URL = "https://docs.aegis-stack.io/"

# ``copier.yml``'s default for ``project_description``: a project that kept it
# has no description of its own.
STOCK_DESCRIPTION = "A production-ready async Python application built with Aegis Stack"


class ComponentNames:
    """Standard component names used throughout the CLI."""

    REDIS = "redis"
    WORKER = "worker"
    SCHEDULER = "scheduler"
    DATABASE = "database"
    BACKEND = "backend"
    FRONTEND = "frontend"
    HTMX = "htmx"
    INGRESS = "ingress"
    OBSERVABILITY = "observability"
    STORAGE = "storage"
    INFERENCE = "inference"
    SECRETS = "secrets"
    DEPLOY = "deploy"
    MCP = "mcp"
    BROWSER = "browser"
    RUNNER = "runner"

    # Ordered list for interactive selection. Worker leads and redis
    # follows the steps that auto-add it (worker bundles redis), so most
    # users never see the redis question; scheduler/database sit early
    # because their answers fix the project's database engine, which
    # later questions (AI storage) reuse.
    INFRASTRUCTURE_ORDER = [
        WORKER,
        SCHEDULER,
        DATABASE,
        REDIS,
        STORAGE,
        INGRESS,
        OBSERVABILITY,
        HTMX,
        INFERENCE,
        SECRETS,
        DEPLOY,
        MCP,
        BROWSER,
        RUNNER,
    ]


class ServiceNames:
    """Migration-registry names for in-tree services.

    These key ``MIGRATION_SPECS`` and drive the spec-variant resolution in
    ``aegis.core.migration_generator`` (per-user insights,
    schema-qualified finance). Distinct from a spec's ``category``, which
    groups a service rather than naming its migration.
    """

    INSIGHTS = "insights"
    FINANCE = "finance"
    FINANCE_AUTH_LINK = "finance_auth_link"


class StorageBackends:
    """Storage backend options used by scheduler and database."""

    MEMORY = "memory"
    SQLITE = "sqlite"
    POSTGRES = "postgres"

    SCHEDULER_DEFAULT = MEMORY  # jobs held in the process
    DATABASE_DEFAULT = SQLITE


class DatabaseSchemas:
    """Postgres schema names owned by in-tree services and components.

    Schemas are a Postgres feature: SQLite has no equivalent, so
    a model's ``__table_args__`` carries the schema on Postgres only
    and the same declaration renders correctly on both.
    """

    PUBLIC = "public"
    FINANCE = "finance"
    SCHEDULER = "scheduler"


class PostgresProviders:
    """Provider/host for a PostgreSQL database engine.

    Neon is not a separate engine, it is a place to run Postgres. ``container``
    runs a local postgres:16 service (dev and prod); ``neon`` targets Neon
    serverless Postgres (cloud) in production while still using the local
    container for development.
    """

    CONTAINER = "container"
    NEON = "neon"

    ALL = [CONTAINER, NEON]

    DEFAULT = CONTAINER


class WorkerBackends:
    """Worker backend options for task processing."""

    ARQ = "arq"
    TASKIQ = "taskiq"
    DRAMATIQ = "dramatiq"

    ALL = [ARQ, TASKIQ, DRAMATIQ]

    DEFAULT = ARQ


class AIFrameworks:
    """AI framework options for the AI service."""

    PYDANTIC_AI = "pydantic-ai"
    LANGCHAIN = "langchain"

    ALL = [PYDANTIC_AI, LANGCHAIN]


class AIProviders:
    """AI provider options for the AI service."""

    # Provider identifiers
    PUBLIC = "public"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    GROQ = "groq"
    MISTRAL = "mistral"
    COHERE = "cohere"
    OLLAMA = "ollama"
    LLAMACPP = "llamacpp"  # the inference component's llama-server
    SPLASH = "splash"  # the inference component's Splash (Apple silicon)

    # Served by the inference component, each by the engine of its name.
    LOCAL = {OLLAMA, LLAMACPP, SPLASH}
    # All valid providers (used for validation)
    ALL = {PUBLIC, OPENAI, ANTHROPIC, GOOGLE, GROQ, MISTRAL, COHERE} | LOCAL

    # Default providers for bracket syntax (non-interactive)
    DEFAULT = [PUBLIC]

    # Default providers for interactive mode. LLM7.io (the "public"
    # provider) is the only one that works immediately with no signup or
    # API key, so it is the only default.
    INTERACTIVE_DEFAULTS = [PUBLIC]

    # Provider display information: (id, display_name, description, pricing, is_recommended)
    # Only LLM7.io is recommended/pre-checked: everything else (including
    # Ollama, which needs a local install) is a deliberate opt-in. Pricing
    # notes verified 2026-06: Google's free tier covers Flash models only
    # since April 2026; Groq's free tier survives the Nvidia licensing deal.
    PROVIDER_INFO: list[tuple[str, str, str, str, bool]] = [
        (PUBLIC, "LLM7.io", "Free public endpoint", "Free, no API key", True),
        (OPENAI, "OpenAI", "GPT models", "Paid", False),
        (ANTHROPIC, "Anthropic", "Claude models", "Paid", False),
        (GOOGLE, "Google", "Gemini models", "Free tier (Flash only)", False),
        (GROQ, "Groq", "Fast inference", "Free tier", False),
        (MISTRAL, "Mistral", "Open models", "Mostly paid", False),
        (COHERE, "Cohere", "Enterprise focus", "Limited free", False),
        (OLLAMA, "Ollama", "Local inference", "Free (local)", False),
        (LLAMACPP, "llama.cpp", "Local inference", "Free (local)", False),
        (SPLASH, "Splash", "Local inference (Apple silicon)", "Free (local)", False),
    ]


class PaymentProviders:
    """Payment provider options for the payment service."""

    STRIPE = "stripe"

    ALL = [STRIPE]

    DEFAULT = STRIPE


class InferenceEngines:
    """The inference component's chat model server: what serves local
    models to chat with, or none where it runs only its other servers."""

    OLLAMA = "ollama"
    LLAMACPP = "llamacpp"  # llama.cpp's llama-server, one model
    # Splash, one model, on Apple silicon: on the host whatever the
    # placement (it runs on Metal, so it has no compose service).
    SPLASH = "splash"
    NONE = "no_chat"  # not ``none``: in the brackets that is no speech server

    ALL = [OLLAMA, LLAMACPP, SPLASH]  # the servers
    CONTAINERS = [OLLAMA, LLAMACPP]  # those with a compose service, named as they are
    CHOICES = [*ALL, NONE]
    DEFAULT = OLLAMA


class InferencePlacement:
    """Where the inference engine runs: on the machine (where a Mac's GPU
    is), or as a compose service."""

    HOST = "host"
    DOCKER = "docker"

    ALL = [HOST, DOCKER]
    DEFAULT = HOST


class InferenceSpeech:
    """The speech server the inference component runs beside its engine,
    where the engine runs; ai[voice] speaks through it (SPEECH_BASE_URL)."""

    NONE = "none"
    KOKORO_FASTAPI = "kokoro_fastapi"

    ALL = [NONE, KOKORO_FASTAPI]
    DEFAULT = NONE
    # Each server's compose service.
    SERVICES = {KOKORO_FASTAPI: "kokoro-fastapi"}


class InferenceHearing:
    """The hearing server the inference component runs: an OpenAI-compatible
    transcription server ai[voice] hears through (HEARING_BASE_URL). It runs
    in Docker wherever the engine does."""

    NONE = "none"
    SPEACHES = "speaches"

    ALL = [NONE, SPEACHES]
    DEFAULT = NONE
    # Each server's compose service.
    SERVICES = {SPEACHES: "speaches"}


class InferenceEmbeddings:
    """The embeddings server the inference component runs: a llama.cpp
    server holding one embedding model, which RAG embeds through
    (EMBEDDINGS_BASE_URL) in place of a model in the app. It runs in Docker
    wherever the engine does."""

    NONE = "none"
    EMBEDDINGS = "embeddings"  # not ``llamacpp``: in the brackets that is the engine

    ALL = [NONE, EMBEDDINGS]
    DEFAULT = NONE
    # Each server's compose service.
    SERVICES = {EMBEDDINGS: "embeddings"}


class SecretsBackends:
    """Where the secrets component keeps writable credentials. The database
    is the one durable store every stack can have; Vault or a cloud manager
    would be further values behind the same ``app.core.secrets`` calls."""

    DATABASE = "database"
    ALL = [DATABASE]
    DEFAULT = DATABASE


class DeployTargets:
    """Where the deploy component runs the app. ``compose`` is Docker
    Compose on a host (what ``aegis deploy`` does); ECS would be a
    further value behind the same ``app.core.runtime`` calls."""

    COMPOSE = "compose"
    ALL = [COMPOSE]
    DEFAULT = COMPOSE


class OllamaMode:
    """Ollama deployment mode options. No longer asked: ``ollama_mode`` is
    computed from the inference component's answers (copier.yml)."""

    HOST = "host"  # Connect to Ollama running on host machine
    DOCKER = "docker"  # Run Ollama in Docker container
    NONE = "none"  # No Ollama (using cloud provider)

    ALL = [HOST, DOCKER, NONE]

    # Default URLs for each mode
    HOST_URL = "http://host.docker.internal:11434"  # For Mac/Windows Docker
    DOCKER_URL = "http://ollama:11434"  # For Docker service


class AuthLevels:
    """Auth level options for the auth service."""

    BASIC = "basic"
    RBAC = "rbac"
    ORG = "org"

    ALL = [BASIC, RBAC, ORG]


class AnswerKeys:
    """Keys in Copier .copier-answers.yml configuration."""

    ANSWERS_FILENAME = ".copier-answers.yml"

    # Component include flags
    HTMX = "include_htmx"
    SCHEDULER = "include_scheduler"
    WORKER = "include_worker"
    REDIS = "include_redis"
    DATABASE = "include_database"
    CACHE = "include_cache"
    INGRESS = "include_ingress"
    OBSERVABILITY = "include_observability"
    STORAGE = "include_storage"
    BROWSER = "include_browser"
    RUNNER = "include_runner"

    # Service include flags
    AUTH = "include_auth"
    AI = "include_ai"
    COMMS = "include_comms"
    INSIGHTS = "include_insights"
    PAYMENT = "include_payment"
    BLOG = "include_blog"
    FINANCE = "include_finance"
    DOCUMENTS = "include_documents"
    RESEARCH = "include_research"
    MEETINGS = "include_meetings"
    TRACKER = "include_tracker"

    # Service names (used for selection/lookup)
    SERVICE_AUTH = "auth"
    SERVICE_AI = "ai"
    SERVICE_COMMS = "comms"
    SERVICE_INSIGHTS = "insights"
    SERVICE_PAYMENT = "payment"
    SERVICE_BLOG = "blog"
    SERVICE_FINANCE = "finance"
    SERVICE_DOCUMENTS = "documents"
    SERVICE_RESEARCH = "research"

    # Insights source flags
    INSIGHTS_GITHUB = "insights_github"
    INSIGHTS_PYPI = "insights_pypi"
    INSIGHTS_PLAUSIBLE = "insights_plausible"
    INSIGHTS_REDDIT = "insights_reddit"
    INSIGHTS_PER_USER = "insights_per_user"

    # Finance source flags
    FINANCE_PLAID = "finance_plaid"
    FINANCE_SNAPTRADE = "finance_snaptrade"

    # Payment configuration
    PAYMENT_PROVIDER = "payment_provider"

    # Configuration values
    SCHEDULER_BACKEND = "scheduler_backend"
    WORKER_BACKEND = "worker_backend"
    DATABASE_ENGINE = "database_engine"
    POSTGRES_PROVIDER = "postgres_provider"
    AI_FRAMEWORK = "ai_framework"
    AI_PROVIDERS = "ai_providers"
    AI_BACKEND = "ai_backend"
    AI_WITH_PERSISTENCE = "ai_with_persistence"
    AI_RAG = "ai_rag"
    AUTH_LEVEL = "auth_level"
    AUTH_RBAC = "include_auth_rbac"
    AUTH_ORG = "include_auth_org"
    AUTH_OAUTH = "include_oauth"
    AUTH_GUEST = "include_auth_guest"
    AI_VOICE = "ai_voice"
    AI_EVALS = "ai_evals"
    AI_RAG_EMBED_SERVER = "ai_rag_embed_server"
    OLLAMA_MODE = "ollama_mode"
    INFERENCE = "include_inference"
    INFERENCE_ENGINE = "inference_engine"
    INFERENCE_PLACEMENT = "inference_placement"
    INFERENCE_SPEECH = "inference_speech"
    INFERENCE_HEARING = "inference_hearing"
    INFERENCE_EMBEDDINGS = "inference_embeddings"
    SECRETS = "include_secrets"
    SECRETS_BACKEND = "secrets_backend"
    DEPLOY = "include_deploy"
    MCP = "include_mcp"
    DEPLOY_TARGET = "deploy_target"
    PROJECT_SLUG = "project_slug"
    SRC_PATH = "_src_path"

    @classmethod
    def include_key(cls, name: str) -> str:
        """Generate include key for component/service name.

        Options are dropped (``database[sqlite]`` -> ``include_database``):
        a bracketed key matches no copier question and lingers in the
        answers file through every later update.
        """
        return f"include_{name.split('[', 1)[0]}"

    @classmethod
    def answers_path(cls, project_slug: str) -> str:
        """The answers file for a render, inside the project.

        Given a bare name, copier 9.15+ writes it where it was told to copy
        to: beside the project, where ``aegis update`` never finds it.
        """
        return f"{project_slug}/{cls.ANSWERS_FILENAME}"


class Messages:
    """User-facing CLI messages."""

    # Section headers and separators
    SEPARATOR_WIDTH = 40
    SEPARATOR = "=" * SEPARATOR_WIDTH

    SECTION_COMPONENT_SELECTION = "Component Selection"
    SECTION_SERVICE_SELECTION = "Service Selection"
    SECTION_COMPONENT_REMOVAL = "Component Removal"
    SECTION_SERVICE_REMOVAL = "Service Removal Selection"
    SECTION_SCHEDULER_PERSISTENCE = "Scheduler Persistence"
    SECTION_DATABASE_ENGINE = "Database Engine"
    SECTION_AI_FRAMEWORK = "AI Framework Selection"
    SECTION_AI_BACKEND = "AI Conversation Persistence"
    SECTION_AI_PROVIDERS = "AI Provider Selection"

    # Git validation
    GIT_NOT_INITIALIZED = "Project is not in a git repository"
    GIT_REQUIRED_HINT = "Copier updates require git for change tracking"
    GIT_INIT_HINT = (
        "Projects created with 'aegis init' should have git initialized automatically"
    )
    GIT_MANUAL_INIT = (
        "If you created this project manually, run: "
        "git init && git add . && git commit -m 'Initial commit'"
    )

    # Copier project validation
    NOT_COPIER_PROJECT = "Project was not generated with Copier"

    # Interactive mode
    INTERACTIVE_IGNORES_ARGS = "Warning: --interactive flag ignores component arguments"
    NO_COMPONENTS_SELECTED = "No components selected"
    NO_SERVICES_SELECTED = "No services selected"

    # Next steps messages
    NEXT_STEPS_HEADER = "Next steps:"
    NEXT_STEP_MAKE_CHECK = "   1. Run 'make check' to verify the update"
    NEXT_STEP_TEST = "   2. Test your application"
    NEXT_STEP_COMMIT = "   3. Commit the changes with: git add . && git commit"

    REVIEW_CHANGES_HEADER = "Review changes:"
    REVIEW_DOCKER_COMPOSE = "   git diff docker-compose.yml"
    REVIEW_PYPROJECT = "   git diff pyproject.toml"

    @classmethod
    def copier_only_command(cls, command_name: str) -> str:
        """Generate message for Copier-only command."""
        from .i18n import t

        return t("shared.copier_only", command=command_name)

    @classmethod
    def print_section_header(cls, title: str, newline_before: bool = False) -> None:
        """Print a section header with separator."""
        import typer

        if newline_before:
            typer.echo()
        typer.echo(title)
        typer.echo(cls.SEPARATOR)

    @classmethod
    def print_next_steps(cls, rebuild: bool = False) -> None:
        """Print standard next steps message; ``rebuild`` first when what
        was added brings Python dependencies the image does not have."""
        import typer

        from .i18n import t

        typer.echo(f"\n{t('shared.next_steps')}")
        cls.print_rebuild(rebuild)
        typer.echo(t("shared.next_make_check"))
        typer.echo(t("shared.next_test"))
        typer.echo(t("shared.next_commit"))

    @classmethod
    def print_rebuild(cls, rebuild: bool) -> None:
        """The rebuild step, when a command changed what the project's image
        installs (``aegis.core.project_deps``)."""
        import typer

        from .i18n import t

        if rebuild:
            typer.echo(t("shared.next_rebuild"))

    @classmethod
    def print_review_changes(cls) -> None:
        """Print standard review changes message."""
        import typer

        from .i18n import t

        typer.echo(f"\n{t('shared.review_header')}")
        typer.echo(t("shared.review_docker"))
        typer.echo(t("shared.review_pyproject"))
