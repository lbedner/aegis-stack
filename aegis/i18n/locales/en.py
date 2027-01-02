"""English locale — canonical message definitions for Aegis Stack CLI."""

MESSAGES: dict[str, str] = {
    # ── Validation ─────────────────────────────────────────────────────
    "validation.invalid_name": (
        "Invalid project name. Only letters, numbers, hyphens, "
        "and underscores are allowed."
    ),
    "validation.reserved_name": "'{name}' is a reserved name.",
    "validation.inference_runs_nothing": "inference[no_chat] runs no chat model server, and with no other server it runs nothing: add one (embeddings, kokoro_fastapi or speaches), or leave the inference component out.",
    "validation.rag_no_embedder": "RAG is set to embed through a server (embed_server), and this stack would have nothing to embed with: no embeddings server, no Ollama and no OpenAI provider. Add inference[embeddings], or keep the model in the app (embed_in_process).",
    "validation.local_provider_engine": "The {providers} AI provider needs the inference component's engine of the same name; the engine here is '{engine}'.",
    "validation.ai_db_engine_mismatch": "Cannot use AI storage backend '{backend}': the project's database engine is '{engine}'. They must match.",
    "validation.name_too_long": (
        "Project name too long. Maximum 50 characters allowed."
    ),
    "validation.invalid_python": (
        "Invalid Python version '{version}'. Must be one of: {supported}"
    ),
    "validation.unknown_service": "Unknown service: {name}",
    "validation.unknown_services": "Unknown services: {names}",
    "validation.evals_needs_pydantic_ai": "ai[evals] needs Pydantic AI: its harness scores Pydantic AI tool calls, which {framework} does not record",
    "validation.evals_needs_database": "ai[evals] needs a database: its datasets and runs are rows (add sqlite or postgres, e.g. ai[sqlite, evals])",
    "validation.unknown_component": "Unknown component: {name}",
    # ── Init command ───────────────────────────────────────────────────
    "init.title": "Aegis Stack Project Initialization",
    "init.location": "Location:",
    "init.template_version": "Template Version:",
    "init.dir_exists": "Directory '{path}' already exists",
    "init.dir_exists_hint": "Use --force to overwrite or choose a different name",
    "init.overwriting": "Overwriting existing directory: {path}",
    "init.services_require": "Services require components: {components}",
    "init.compat_errors": "Service-component compatibility errors:",
    "init.suggestion_add": (
        "Suggestion: Add missing components --components {components}"
    ),
    "init.suggestion_remove": (
        "Or remove --components to let services auto-add dependencies."
    ),
    "init.suggestion_interactive": (
        "Alternatively, use interactive mode to auto-add service dependencies."
    ),
    "init.auto_detected_scheduler": (
        "Auto-detected: Scheduler with {backend} persistence"
    ),
    "init.auto_added_deps": "Auto-added dependencies: {deps}",
    "init.auto_added_by_services": "Auto-added by services:",
    "init.required_by": "required by {services}",
    "init.config_title": "Project Configuration",
    "init.config_name": "Name:",
    "init.config_core": "Core:",
    "init.config_infra": "Infrastructure:",
    "init.config_web_frontend": "Web frontend:",
    "init.config_services": "Services:",
    "init.component_files": "Component Files:",
    "init.entrypoints": "Entrypoints:",
    "init.worker_queues": "Worker Queues:",
    "init.dependencies": "Dependencies to be installed:",
    "init.confirm_create": "Create this project?",
    "init.cancelled": "Project creation cancelled",
    "init.removing_dir": "Removing existing directory: {path}",
    "init.creating": "Creating project: {name}",
    "init.error": "Error creating project: {error}",
    "init.replay_hint": "Recreate this stack anytime:",
    # ── Interactive: section headers ───────────────────────────────────
    "interactive.component_selection": "Component Selection",
    "interactive.service_selection": "Service Selection",
    "interactive.core_included": (
        "Core components ({components}) included automatically"
    ),
    "interactive.infra_header": "Infrastructure Components:",
    "interactive.services_intro": (
        "Services provide business logic functionality for your application."
    ),
    # ── Component descriptions ──────────────────────────────────────────
    "component.backend": "FastAPI on uvicorn or granian, lifecycle hooks, in-memory request metrics, API load testing for every route",
    "component.frontend": "Flet, ships with the Overseer system dashboard",
    "component.redis": "Redis for caching, sessions, pub/sub",
    "component.worker": "Pluggable Arq, Taskiq, or Dramatiq",
    "component.scheduler": "APScheduler with persistent jobs",
    "component.database": "Postgres (self-hosted or Neon serverless) or SQLite + SQLModel ORM",
    "component.ingress": "Traefik v3 reverse proxy with TLS",
    "component.observability": "Pydantic Logfire tracing + metrics + logging",
    "component.inference": "Local AI models via Ollama, llama.cpp or Splash, speech via Kokoro, hearing via speaches, embeddings via llama.cpp",
    "component.secrets": "Encrypted credential store: keys set while the app runs, checked with the provider on paste, never shown again",
    "component.deploy": "Deployment target (Docker Compose), read by the Overseer",
    "component.mcp": "Serves the app's own tools to Claude Desktop, Claude Code or a local model over MCP: the tools you grant, never a write",
    "component.browser": "Remote Chromium in its own container, driven over Playwright: JavaScript pages, sign-ins, a bot that joins a meeting",
    "component.runner": "Work the app sends out to a coding agent: a queue of runs, and a runner on any machine with the repository that answers them",
    "component.storage": "S3 object storage for the files an app keeps, SeaweedFS in dev",
    "component.htmx": "Server-rendered pages at `/`: Jinja2 + htmx + Alpine, Tailwind/DaisyUI styling",
    # ── Service descriptions ────────────────────────────────────────────
    "service.auth": "Persistent sessions with refresh-token rotation, GitHub/Google sign-in, RBAC, multi-tenant Organizations",
    "service.ai": "Conversational agents, RAG, model catalog, TTS and STT (PydanticAI / LangChain across 7 providers)",
    "service.comms": "Transactional email (Resend) + SMS / voice (Twilio)",
    "service.documents": "Content-addressed document store, deduped, with page-addressed extraction",
    "service.research": "Outside posts and threads, collected by saved searches",
    "service.tracker": "GitHub milestones and issues, kept in the app's own tables",
    "service.meetings": "A bot that joins Google Meet as its own agent: transcript, notes, threads, people, what keeps coming up, joined from its calendar",
    "service.blog": "Markdown publishing with drafts, tags, and an Overseer editor",
    "service.insights": "Adoption metrics across GitHub, PyPI, Plausible, Reddit",
    "service.payment": "Stripe checkout, subscriptions, refunds, disputes",
    "service.finance": "Personal finance aggregation (accounts, transactions, net worth, import)",
    # ── Interactive: component prompts ─────────────────────────────────
    "interactive.add_prompt": "Add {name}? {description}",
    "interactive.add_with_redis": "Add {name}? {description} (will auto-add Redis)",
    "interactive.worker_configured": "Worker with {backend} backend configured",
    # ── Interactive: scheduler ─────────────────────────────────────────
    "interactive.scheduler_persistence": "Scheduler Persistence:",
    "interactive.persist_prompt": (
        "Do you want to persist scheduled jobs? "
        "(Enables job history, recovery after restarts)"
    ),
    "interactive.scheduler_db_configured": ("Scheduler + {engine} database configured"),
    "interactive.bonus_backup": "Bonus: Adding database backup job",
    "interactive.backup_desc": (
        "Scheduled daily database backup job included (runs at 2 AM)"
    ),
    # ── Interactive: database engine ───────────────────────────────────
    "interactive.db_engine_label": "{context} Database Engine:",
    "interactive.db_select": "Select database engine:",
    "interactive.db_sqlite": "SQLite - Simple, file-based (good for development)",
    "interactive.db_postgres": (
        "PostgreSQL - Production-ready, multi-container support"
    ),
    "interactive.db_reuse": "Using previously selected database: {engine}",
    # ── Interactive: PostgreSQL host (provider) ────────────────────────
    "interactive.db_provider_select": "Select PostgreSQL host:",
    "interactive.db_provider_container": (
        "Local container - postgres:16 in Docker (dev and prod)"
    ),
    "interactive.db_provider_neon": (
        "Neon - serverless Postgres (cloud in prod, local container in dev)"
    ),
    # ── Interactive: worker backend ────────────────────────────────────
    "interactive.worker_label": "Worker Backend:",
    "interactive.worker_select": "Select worker backend:",
    "interactive.worker_arq": "arq - Async, lightweight (default)",
    "interactive.worker_dramatiq": (
        "Dramatiq - Process-based, ideal for CPU-bound work"
    ),
    "interactive.worker_taskiq": (
        "TaskIQ - Async, framework-style with per-queue brokers"
    ),
    # ── Interactive: auth ──────────────────────────────────────────────
    "interactive.auth_header": "Authentication Services:",
    "interactive.auth_level_label": "Authentication Level:",
    "interactive.auth_select": "What type of authentication?",
    "interactive.auth_basic": "Basic - Email/password login",
    "interactive.auth_rbac": "With Roles - + role-based access control (experimental)",
    "interactive.auth_org": "With Organizations - + multi-tenant support (experimental)",
    "interactive.auth_selected": "Selected auth level: {level}",
    "interactive.auth_db_required": "Database Required:",
    "interactive.auth_db_reason": (
        "Authentication requires a database for user storage"
    ),
    "interactive.auth_db_details": "(user accounts, sessions, JWT tokens)",
    "interactive.auth_db_already": "Database component already selected",
    "interactive.auth_db_confirm": "Continue and add database component?",
    "interactive.auth_cancelled": "Authentication service cancelled",
    "interactive.auth_db_configured": "Authentication + Database configured",
    # ── Interactive: AI service ────────────────────────────────────────
    "interactive.ai_header": "AI & Machine Learning Services:",
    "interactive.ai_framework_label": "AI Framework Selection:",
    "interactive.ai_framework_intro": "Choose your AI framework:",
    "interactive.ai_pydanticai": (
        "PydanticAI - Type-safe, Pythonic AI framework (recommended)"
    ),
    "interactive.ai_langchain": (
        "LangChain - Popular framework with extensive integrations"
    ),
    "interactive.ai_use_pydanticai": "Use PydanticAI? (recommended)",
    "interactive.ai_selected_framework": "Selected framework: {framework}",
    "interactive.ai_tracking_context": "AI Usage Tracking",
    "interactive.ai_tracking_label": "LLM Usage Tracking:",
    "interactive.ai_tracking_prompt": (
        "Enable usage tracking? (token counts, costs, conversation history)"
    ),
    "interactive.ai_sync_label": "LLM Catalog Sync:",
    "interactive.ai_sync_desc": (
        "Syncing fetches latest model data from OpenRouter/LiteLLM APIs"
    ),
    "interactive.ai_sync_time": (
        "This requires network access and takes ~30-60 seconds"
    ),
    "interactive.ai_sync_prompt": ("Sync LLM catalog during project generation?"),
    "interactive.ai_sync_will": ("LLM catalog will be synced after project generation"),
    "interactive.ai_sync_skipped": (
        "LLM sync skipped - static fixture data will be available"
    ),
    "interactive.ai_provider_label": "AI Provider Selection:",
    "interactive.ai_provider_intro": (
        "Choose AI providers to include (multiple selection supported)"
    ),
    "interactive.ai_provider_options": "Provider Options:",
    "interactive.ai_provider_recommended": "(Recommended)",
    "interactive.ai_provider.public": "LLM7.io - Free public endpoint (No API key)",
    "interactive.ai_provider.openai": "OpenAI - GPT models (Paid)",
    "interactive.ai_provider.anthropic": "Anthropic - Claude models (Paid)",
    "interactive.ai_provider.google": "Google - Gemini models (Free tier, Flash only)",
    "interactive.ai_provider.groq": "Groq - Fast inference (Free tier)",
    "interactive.ai_provider.mistral": "Mistral - Open models (Mostly paid)",
    "interactive.ai_provider.cohere": "Cohere - Enterprise focus (Limited free)",
    "interactive.ai_provider.ollama": "Ollama - Local inference (Free)",
    "interactive.ai_no_providers": (
        "No providers selected, adding recommended defaults..."
    ),
    "interactive.ai_selected_providers": "Selected providers: {providers}",
    "interactive.ai_deps_optimized": (
        "Dependencies will be optimized for your selection"
    ),
    "interactive.ai_ollama_label": "Local Model Server:",
    "interactive.ai_ollama_intro": "Where does the local model server (Ollama or llama.cpp) run?",
    "interactive.ai_ollama_host": "Host - Connect to the one running on your machine (Mac/Windows)",
    "interactive.ai_ollama_docker": "Docker - Run it in a Docker container (Linux/Deploy)",
    "interactive.ai_ollama_host_prompt": "Connect to the server on the host? (recommended for Mac/Windows)",
    "interactive.ai_ollama_host_ok": "The app will reach it at host.docker.internal",
    "interactive.ai_ollama_host_hint": "Make sure it is running: ollama serve, or llama-server",
    "interactive.ai_ollama_docker_ok": "Its service will be added to docker-compose.yml",
    "interactive.ai_ollama_docker_hint": (
        "Note: First startup may take time to download models"
    ),
    "interactive.inference_speech": "Run a speech server (Kokoro-FastAPI) beside it, for ai[voice]?",
    "interactive.inference_hearing": "Run a hearing server (speaches) beside it, for ai[voice]?",
    "interactive.inference_embeddings": "Run an embeddings server (llama.cpp) beside it, for RAG?",
    "interactive.ai_rag_label": "RAG (Retrieval-Augmented Generation):",
    "interactive.ai_rag_prompt": (
        "Enable RAG for document indexing and semantic search?"
    ),
    "interactive.ai_rag_enabled": "RAG enabled with ChromaDB vector store",
    "interactive.ai_rag_embed": "Embed with {embedder}, so the app holds no embedding model (and no torch)?",
    "interactive.ai_rag_embed_server": "an embeddings server (its own container)",
    "interactive.ai_voice_label": "Voice (Text-to-Speech & Speech-to-Text):",
    "interactive.ai_voice_prompt": (
        "Enable voice capabilities? (TTS and STT for voice interactions)"
    ),
    "interactive.ai_voice_enabled": "Voice enabled with TTS and STT support",
    "interactive.ai_db_already": ("Database already selected - usage tracking enabled"),
    "interactive.ai_db_added": ("Database ({backend}) added for usage tracking"),
    "interactive.ai_configured": "AI service configured",
    # ── Shared: validation ──────────────────────────────────────────────
    "shared.not_copier_project": ("Project at {path} was not generated with Copier."),
    "shared.copier_only": (
        "The 'aegis {command}' command only works with Copier-generated projects."
    ),
    "shared.regenerate_hint": (
        "To add components, regenerate the project with the new components included."
    ),
    "shared.git_not_initialized": "Project is not in a git repository",
    "shared.git_required": "Copier updates require git for change tracking",
    "shared.git_init_hint": (
        "Projects created with 'aegis init' should have git initialized automatically"
    ),
    "shared.git_manual_init": (
        "If you created this project manually, run: "
        "git init && git add . && git commit -m 'Initial commit'"
    ),
    "shared.empty_component": "Empty component name is not allowed",
    "shared.empty_service": "Empty service name is not allowed",
    # ── Shared: next steps / review ──────────────────────────────────
    "shared.next_steps": "Next steps:",
    "shared.next_rebuild": "   First, rebuild the image for its new dependencies: make rebuild",
    "shared.next_make_check": "   1. Run 'make check' to verify the update",
    "shared.next_test": "   2. Test your application",
    "shared.next_commit": "   3. Commit the changes with: git add . && git commit",
    "shared.review_header": "Review changes:",
    "shared.review_docker": "   git diff docker-compose.yml",
    "shared.review_pyproject": "   git diff pyproject.toml",
    "shared.operation_cancelled": "Operation cancelled",
    "shared.interactive_ignores_args": (
        "Warning: --interactive flag ignores component arguments"
    ),
    "shared.no_components_selected": "No components selected",
    "shared.no_services_selected": "No services selected",
    # ── Add command ──────────────────────────────────────────────────
    "add.title": "Aegis Stack - Add Components",
    "add.project": "Project: {path}",
    "add.error_no_args": (
        "Error: components argument is required (or use --interactive)"
    ),
    "add.usage_hint": "Usage: aegis add scheduler,worker",
    "add.interactive_hint": "Or: aegis add --interactive",
    "add.auto_added_deps": "Auto-added dependencies: {deps}",
    "add.validation_failed": "Component validation failed: {error}",
    "add.load_config_failed": "Failed to load project configuration: {error}",
    "add.already_enabled": "Already enabled: {components}",
    "add.all_enabled": "All requested components are already enabled!",
    "add.components_to_add": "Components to add:",
    "add.scheduler_backend": "Scheduler backend: {backend}",
    "add.confirm": "Add these components?",
    "add.updating": "Updating project...",
    "add.adding": "Adding {component}...",
    "add.added_files": "Added {count} files",
    "add.skipped_files": "Skipped {count} existing files",
    "add.plugins_rerendered": "Re-rendered installed plugin(s) for the new component: {names}",
    "add.specs_need_update": "These already-installed parts branch on this component and still carry their old branch: {names}",
    "add.specs_need_update_hint": "Run 'aegis update' to re-render them.",
    "add.success": "Components added successfully!",
    "add.failed_component": "Failed to add {component}: {error}",
    "add.failed": "Failed to add components: {error}",
    "add.plugin_installing": "Installing plugin: {name}",
    "add.plugin_confirm": "Add plugin {name} to this project?",
    "add.plugin_success": "Plugin {name} installed.",
    "add.invalid_format": "Invalid component format: {error}",
    "add.bracket_override": (
        "Bracket syntax 'scheduler[{engine}]' overrides --backend {backend}"
    ),
    "add.invalid_scheduler_backend": ("Invalid scheduler backend: '{backend}'"),
    "add.invalid_worker_backend": "Invalid worker backend: '{backend}'",
    "add.valid_backends": "Valid options: {options}",
    "add.postgres_coming": "Note: PostgreSQL support coming in future release",
    "add.auto_added_db": ("Auto-added database component for scheduler persistence"),
    "add.generated_migration": "Generated migration: {name}",
    "add.scheduler_db_engine_mismatch": (
        "Cannot use scheduler backend '{backend}': the project's database "
        "engine is '{engine}'. They must match."
    ),
    # ── Remove command ────────────────────────────────────────────────
    "remove.title": "Aegis Stack - Remove Components",
    "remove.project": "Project: {path}",
    "remove.error_no_args": (
        "Error: components argument is required (or use --interactive)"
    ),
    "remove.usage_hint": "Usage: aegis remove scheduler,worker",
    "remove.interactive_hint": "Or: aegis remove --interactive",
    "remove.no_selected": "No components selected for removal",
    "remove.validation_failed": "Component validation failed: {error}",
    "remove.load_config_failed": "Failed to load project configuration: {error}",
    "remove.cannot_remove_core": "Cannot remove core component: {component}",
    "remove.not_enabled": "Not enabled: {components}",
    "remove.nothing_to_remove": "No components to remove!",
    "remove.auto_remove_redis": (
        "Auto-removing redis (no standalone functionality, only used by worker)"
    ),
    "remove.scheduler_persistence_warn": "IMPORTANT: Scheduler Persistence Warning",
    "remove.scheduler_persistence_detail": (
        "Your scheduler uses SQLite for job persistence."
    ),
    "remove.scheduler_db_remains": (
        "The database file at data/scheduler.db will remain."
    ),
    "remove.scheduler_keep_hint": (
        "To keep your job history: Leave the database component"
    ),
    "remove.scheduler_remove_hint": (
        "To remove all data: Also remove the database component"
    ),
    "remove.components_to_remove": "Components to remove:",
    "remove.warning_delete": (
        "WARNING: This will DELETE component files from your project!"
    ),
    "remove.commit_hint": "Make sure you have committed your changes to git.",
    "remove.confirm": "Remove these components?",
    "remove.removing_all": "Removing components...",
    "remove.removing": "Removing {component}...",
    "remove.removed_files": "Removed {count} files",
    "remove.failed_component": "Failed to remove {component}: {error}",
    "remove.success": "Components removed successfully!",
    "remove.failed": "Failed to remove components: {error}",
    "remove.plugin_removing": "Removing plugin: {name}",
    "remove.plugin_confirm": "Remove plugin {name} from this project?",
    "remove.plugin_success": "Plugin {name} removed.",
    "remove.still_required": "Cannot remove {name}: still required by {dependents}",
    "remove.unused_components": (
        "Nothing left in this stack uses: {components}. Left in place."
    ),
    "remove.unused_remove_hint": ("Remove with: aegis remove {components}"),
    "remove.still_required_hint": "Remove dependents first, or pass --force to override.",
    "remove.forcing_required": "Forcing removal of {name}, still required by {dependents}",
    # ── Manual updater ─────────────────────────────────────────────────
    "updater.processing_files": "Processing {count} component files...",
    "updater.drop_revision_failed": "Could not write the revision dropping {name}'s tables: {error}\n   Once the app starts, run: uv run python -m app.cli.migrate_drop remove_{name}",
    "updater.env_note": "Commented out when {name} was removed: no longer a setting.",
    "updater.env_retired": "Commented out in .env (no longer settings): {keys}",
    "updater.updating_shared": "Updating shared template files...",
    "updater.shared_preserved": "Preserved local changes (skipped regen, merge manually): {file}",
    "updater.shared_merged": "Merged template changes into your customized file: {file}",
    "updater.shared_conflict": "Merge conflict (markers written, resolve manually): {file}",
    "updater.running_postgen": "Running post-generation tasks...",
    "updater.deps_synced": "Dependencies synced (uv sync)",
    "updater.code_formatted": "Code formatted (make fix)",
    "migrations.unformatted": "New migrations could not be formatted; run make fix.",
    # ── Project map ──────────────────────────────────────────────────
    "projectmap.new": "NEW",
    # ── Post-generation: setup tasks ──────────────────────────────────
    "postgen.setup_start": "Setting up your project environment...",
    "postgen.deps_installing": "Installing dependencies with uv...",
    "postgen.deps_success": "Dependencies installed successfully",
    "postgen.deps_failed": "Project generation failed: dependency installation failed",
    "postgen.deps_failed_detail": (
        "The generated project files remain in place, but the project is not usable."
    ),
    "postgen.deps_failed_hint": (
        "Fix the dependency issue (check Python version compatibility) and try again."
    ),
    "postgen.deps_warn_failed": "Warning: Dependency installation failed",
    "postgen.deps_manual": "Run 'uv sync' manually after project creation",
    "postgen.deps_timeout": (
        "Warning: Dependency installation timeout - run 'uv sync' manually"
    ),
    "postgen.deps_uv_missing": "Warning: uv not found in PATH",
    "postgen.deps_uv_install": "Install uv first: https://github.com/astral-sh/uv",
    "postgen.deps_warn_error": "Warning: Dependency installation failed: {error}",
    "postgen.env_setup": "Setting up environment configuration...",
    "postgen.encryption_key_created": "Generated ENCRYPTION_KEY in .env for stored secrets (keep it: changing it makes them unreadable)",
    "postgen.env_created": "Environment file created from .env.example",
    "postgen.env_exists": "Environment file already exists",
    "postgen.env_missing": "Warning: No .env.example file found",
    "postgen.env_error": "Warning: Environment setup failed: {error}",
    "postgen.env_manual": "Copy .env.example to .env manually",
    # ── Post-generation: database/migrations ────────────────────────────
    "postgen.db_setup": "Setting up database schema...",
    "postgen.db_success": "Database tables created successfully",
    "postgen.db_alembic_missing": "Warning: Alembic config file not found at {path}",
    "postgen.db_alembic_hint": (
        "Skipping database migration. Please ensure the config file exists "
        "and run 'alembic upgrade head' manually."
    ),
    "postgen.db_failed": "Warning: Database migration setup failed",
    "postgen.db_in_use": (
        "The project's running containers have data/app.db open, and migrating "
        "it from here would leave them reading a broken copy until they "
        "restart. Stop the stack (make stop), run this again, then start it "
        "(make serve-bg)."
    ),
    "postgen.revisions_failed": "Could not derive revisions from the models",
    "postgen.db_manual": "Run 'alembic upgrade head' manually after project creation",
    "postgen.db_timeout": (
        "Warning: Migration setup timeout - run 'alembic upgrade head' manually"
    ),
    "postgen.db_error": "Warning: Migration setup failed: {error}",
    # ── Post-generation: LLM fixtures/sync ────────────────────────────
    "postgen.llm_seeding": "Seeding LLM fixtures...",
    "postgen.llm_seed_success": "LLM fixtures seeded successfully",
    "postgen.llm_seed_failed": "Warning: LLM fixture seeding failed",
    "postgen.llm_seed_manual": (
        "You can seed fixtures manually by running the fixture loader"
    ),
    "postgen.llm_seed_timeout": "Warning: LLM fixture seeding timeout",
    "postgen.llm_seed_error": "Warning: LLM fixture seeding failed: {error}",
    "postgen.llm_syncing": "Syncing LLM catalog from external APIs...",
    "postgen.llm_sync_success": "LLM catalog synced successfully",
    "postgen.llm_sync_failed": "Warning: LLM catalog sync failed",
    "postgen.llm_sync_manual": (
        "Run '{slug} llm sync' manually to populate the catalog"
    ),
    "postgen.llm_sync_timeout": "Warning: LLM catalog sync timeout",
    "postgen.llm_sync_error": "Warning: LLM catalog sync failed: {error}",
    # ── Post-generation: formatting ───────────────────────────────────
    "postgen.format_timeout": (
        "Warning: Formatting timeout - run 'make fix' manually when ready"
    ),
    "postgen.format_error": "Warning: Auto-formatting skipped: {error}",
    "postgen.format_error_manual": "Run 'make fix' manually to format code",
    "postgen.format_start": "Auto-formatting generated code...",
    "postgen.format_success": "Code formatting completed successfully",
    "postgen.format_partial": (
        "Some formatting issues detected, but project created successfully"
    ),
    "postgen.format_manual": "Run 'make fix' manually to resolve remaining issues",
    "postgen.format_hint": "Run 'make fix' to format code when ready",
    "postgen.llm_sync_skipped": "LLM catalog sync skipped",
    "postgen.llm_fixtures_outdated": "Static fixture data loaded (may be outdated)",
    "postgen.llm_sync_hint": "Run '{slug} llm sync' later to get latest model data",
    "postgen.llm_fixtures_fallback": (
        "Static fixture data is available but may be outdated"
    ),
    "postgen.ready": "Project ready to run!",
    "postgen.ready_with_failures": "Project created, but some steps did not finish:",
    "postgen.next_steps": "Next steps:",
    "postgen.next_cd": "   cd {path}",
    "postgen.next_serve": "   make serve",
    "postgen.next_dashboard": "   Open Overseer: {url}",
    # ── Post-generation: project map ──────────────────────────────────
    "projectmap.title": "Project Structure:",
    "projectmap.components": "Components",
    "projectmap.services": "Business logic",
    "projectmap.models": "Database models",
    "projectmap.cli": "CLI commands",
    "projectmap.entrypoints": "Run targets",
    "projectmap.tests": "Test suite",
    "projectmap.migrations": "Migrations",
    "projectmap.auth": "Authentication",
    "projectmap.ai": "AI conversations",
    "projectmap.comms": "Communications",
    "projectmap.insights": "Adoption metrics",
    "projectmap.payment": "Payments and subscriptions",
    "projectmap.documents": "Document store",
    "projectmap.research": "Saved searches",
    "projectmap.tracker": "Tracked work",
    "projectmap.meetings": "Meeting bot",
    "projectmap.blog": "Markdown blog",
    "projectmap.finance": "Personal finance",
    "projectmap.docs": "Documentation",
    # ── Post-generation: footer ───────────────────────────────────────
    "postgen.docs_link": "Docs: https://docs.aegis-stack.io",
    "postgen.star_prompt": (
        "If Aegis Stack made your life easier, consider leaving a star:"
    ),
    # ── Add-service command ────────────────────────────────────────────
    "add_service.title": "Aegis Stack - Add Services",
    "add_service.project": "Project: {path}",
    "add_service.error_no_args": (
        "Error: services argument is required (or use --interactive)"
    ),
    "add_service.usage_hint": "Usage: aegis add-service auth,ai",
    "add_service.interactive_hint": "Or: aegis add-service --interactive",
    "add_service.interactive_ignores_args": (
        "Warning: --interactive flag ignores service arguments"
    ),
    "add_service.no_selected": "No services selected",
    "add_service.already_enabled": "Already enabled: {services}",
    "add_service.experimental_warning": (
        "{service} is experimental: its schema, APIs and CLI surface may "
        "change between releases."
    ),
    "add_service.all_enabled": "All requested services are already enabled!",
    "add_service.validation_failed": "Service validation failed: {error}",
    "add_service.load_config_failed": ("Failed to load project configuration: {error}"),
    "add_service.services_to_add": "Services to add:",
    "add_service.required_components": ("Required components (will be auto-added):"),
    "add_service.already_have_components": (
        "Already have required components: {components}"
    ),
    "add_service.confirm": "Add these services?",
    "add_service.adding_component": ("Adding required component: {component}..."),
    "add_service.failed_component": ("Failed to add component {component}: {error}"),
    "add_service.added_files": "Added {count} files",
    "add_service.skipped_files": "Skipped {count} existing files",
    "add_service.preserved_files": "{count} shared file(s) need manual review (see messages above)",
    "add_service.adding_service": "Adding service: {service}...",
    "add_service.failed_service": ("Failed to add service {service}: {error}"),
    "add_service.resolve_failed": ("Failed to resolve service dependencies: {error}"),
    "add_service.bootstrap_alembic": "Bootstrapping alembic infrastructure...",
    "add_service.created_file": "Created: {file}",
    "add_service.generated_migration": "Generated migration: {name}",
    "add_service.applying_migrations": "Applying database migrations...",
    "add_service.migration_failed": (
        "Warning: Auto-migration failed. Run 'make migrate' manually."
    ),
    "add_service.success": "Services added successfully!",
    "add_service.failed": "Failed to add services: {error}",
    "add_service.commit_or_stash": (
        "Commit or stash your changes before running 'aegis add-service': "
        "a failed add is undone by resetting to the last commit."
    ),
    "add_service.help_opt_finish": "Finish a previous add that stopped on conflicts: write and apply its migrations",
    "add_service.finish_nothing": "No conflicted add pending - nothing to finish",
    "add_service.rolled_back": "Nothing was added. {detail}",
    "add_service.auth_setup": "Auth Service Setup:",
    "add_service.auth_create_users": "   1. Create test users: {cmd}",
    "add_service.auth_view_routes": "   2. View auth routes: {url}",
    "add_service.ai_setup": "AI Service Setup:",
    "add_service.ai_set_provider": (
        "   1. Set {env_var} in .env (openai, anthropic, google, groq)"
    ),
    "add_service.ai_set_api_key": ("   {step}. Set provider API key ({env_var}, etc.)"),
    "add_service.ai_test_cli": "   {step}. Test with CLI: {cmd}",
    # ── Remove-service command ─────────────────────────────────────────
    "remove_service.title": "Aegis Stack - Remove Services",
    "remove_service.project": "Project: {path}",
    "remove_service.error_no_args": (
        "Error: services argument is required (or use --interactive)"
    ),
    "remove_service.usage_hint": "Usage: aegis remove-service auth,ai",
    "remove_service.interactive_hint": "Or: aegis remove-service --interactive",
    "remove_service.interactive_ignores_args": (
        "Warning: --interactive flag ignores service arguments"
    ),
    "remove_service.no_selected": "No services selected for removal",
    "remove_service.not_enabled": "Not enabled: {services}",
    "remove_service.nothing_to_remove": "No services to remove!",
    "remove_service.validation_failed": "Service validation failed: {error}",
    "remove_service.load_config_failed": (
        "Failed to load project configuration: {error}"
    ),
    "remove_service.services_to_remove": "Services to remove:",
    "remove_service.auth_warning": "IMPORTANT: Auth Service Warning",
    "remove_service.auth_delete_intro": "Removing auth service will delete:",
    "remove_service.auth_delete_endpoints": ("User authentication API endpoints"),
    "remove_service.auth_delete_models": ("User model and authentication services"),
    "remove_service.auth_delete_jwt": "JWT token handling code",
    "remove_service.auth_db_note": (
        "Note: Database tables and alembic migrations are NOT deleted."
    ),
    "remove_service.warning_delete": (
        "WARNING: This will DELETE service files from your project!"
    ),
    "remove_service.confirm": "Remove these services?",
    "remove_service.removing": "Removing service: {service}...",
    "remove_service.failed_service": ("Failed to remove service {service}: {error}"),
    "remove_service.removed_files": "Removed {count} files",
    "remove_service.success": "Services removed successfully!",
    "remove_service.failed": "Failed to remove services: {error}",
    # ── Version command ────────────────────────────────────────────────
    "version.info": "Aegis Stack CLI v{version}",
    # ── Components command ─────────────────────────────────────────────
    "components.core_title": "CORE COMPONENTS",
    "components.backend_desc": (
        "  backend      - FastAPI backend server (always included)"
    ),
    "components.frontend_desc": (
        "  frontend     - Flet frontend interface (always included)"
    ),
    "components.infra_title": "INFRASTRUCTURE COMPONENTS",
    "components.frontend_title": "FRONTEND COMPONENTS",
    "components.requires": "Requires: {deps}",
    "components.recommends": "Recommends: {deps}",
    "components.usage_hint": (
        "Use 'aegis init PROJECT_NAME --components redis,worker' to select components"
    ),
    # ── Services command ───────────────────────────────────────────────
    "services.title": "AVAILABLE SERVICES",
    "services.category_app": "App Services",
    "services.category_ai": "AI Services",
    "services.category_data": "Data Services",
    "services.category_compute": "Compute Services",
    "services.category_platform": "Platform Services",
    "services.category_stack": "Stack Services",
    "services.requires_components": "Requires components: {deps}",
    "services.recommends_components": "Recommends components: {deps}",
    "services.requires_services": "Requires services: {deps}",
    "services.none_available": "  No services available yet.",
    "services.usage_hint": (
        "Use 'aegis init PROJECT_NAME --services auth' to add services"
    ),
    # ── Update command ─────────────────────────────────────────────────
    "update.title": "Aegis Stack - Update Template",
    "update.not_copier": ("Project at {path} was not generated with Copier."),
    "update.copier_only": (
        "The 'aegis update' command only works with Copier-generated projects."
    ),
    "update.need_regen": ("Projects generated before v0.2.0 need to be regenerated."),
    "update.project": "Project: {path}",
    "update.commit_or_stash": (
        "Commit or stash your changes before running 'aegis update'."
    ),
    "update.clean_required": (
        "Copier requires a clean git tree to safely merge changes."
    ),
    "update.git_clean": "Git tree is clean",
    "update.dirty_tree": "Git tree has uncommitted changes",
    "update.changelog_breaking": "Breaking Changes:",
    "update.changelog_features": "New Features:",
    "update.changelog_fixes": "Bug Fixes:",
    "update.changelog_other": "Other Changes:",
    "update.current_commit": "   Current: {commit}...",
    "update.target_commit": "   Target:  {commit}...",
    "update.unknown_version": ("Warning: Cannot determine current template version"),
    "update.untagged_commit": (
        "Project may have been generated from an untagged commit"
    ),
    "update.custom_template": "Using custom template ({source}): {path}",
    "update.version_info": "Version Information:",
    "update.current_cli": "   Current CLI:      {version}",
    "update.current_template": "   Current Template: {version}",
    "update.current_template_commit": ("   Current Template: {commit}... (commit)"),
    "update.current_template_unknown": "   Current Template: unknown",
    "update.target_template": "   Target Template:  {version}",
    "update.already_at_version": ("Project is already at the requested version"),
    "update.already_at_commit": "Project is already at the target commit",
    "update.ahead_of_target": ("Project is newer than the target template version"),
    "update.ahead_of_target_hint": (
        "Nothing to update. Use --to-version to target a specific version."
    ),
    "update.downgrade_blocked": "Downgrade not supported",
    "update.downgrade_reason": (
        "Copier does not support downgrading to older template versions."
    ),
    "update.changelog": "Changelog:",
    "update.dry_run": "DRY RUN MODE - No changes will be applied",
    "update.preview_header": "What this would do to your files:",
    "update.preview_synced": "   {count} file(s) would be updated",
    "update.preview_conflicts": "   {count} file(s) would need manual resolution:",
    "update.preview_removed": "   {count} file(s) the template no longer ships would be removed",
    "update.preview_more": "      ... and {count} more",
    "update.preview_nothing": "   No file changes - the template output matches this project",
    "update.preview_unavailable": "Could not preview file changes: {error}",
    "update.dry_run_hint": "To apply this update, run:",
    "update.confirm": "Apply this update?",
    "update.cancelled": "Update cancelled",
    "update.creating_backup": "Creating backup point...",
    "update.backup_created": "   Backup created: {tag}",
    "update.backup_failed": "Could not create backup point",
    "update.requirement_enabled": "{part} requires {required}: turning {required} on",
    "update.updating": "Updating project...",
    "update.updating_to": "Updating to template version {version}",
    "update.moved_files": ("   Moved {count} new files from nested directory"),
    "update.synced_files": "   Synced {count} template changes",
    "update.merge_conflicts": (
        "   {count} file(s) need manual resolution (each one is named below):"
    ),
    "update.removed_files": "   Removed {count} file(s) the template no longer ships",
    "update.stale_files": (
        "   {count} customized file(s) are no longer part of the template.\n"
        "   They were kept, but nothing loads them any more - review and delete:"
    ),
    "update.shadowed_files": (
        "   {count} template module(s) were NOT written - this project has a\n"
        "   package of the same name beside them, and Python imports that:"
    ),
    "update.answers_backfilled": (
        "   {count} question(s) this version added were answered with the\n"
        "   template default. Edit .copier-answers.yml and update again to change:"
    ),
    "update.finish_pending": (
        "   An update to {ref} is pending, stopped on conflicts.\n"
        "   Nothing was changed. Resolve any file below, then run: aegis update --finish"
    ),
    "update.finish_target_conflict": (
        "An update to {pending} is already pending; you asked for {requested}.\n"
        "   Finish it (aegis update --finish), or abandon it by deleting\n"
        "   .git/aegis-update-pending.json, then re-run for {requested}."
    ),
    "update.finish_template_conflict": (
        "The pending update reads its template from {pending}; you asked for\n"
        "   {requested}. Finish it (aegis update --finish), or abandon it by\n"
        "   deleting .git/aegis-update-pending.json, then re-run."
    ),
    "update.running_postgen": "Running post-generation tasks...",
    "update.skipping_postgen_conflicts": (
        "Skipping post-generation tasks — merge conflicts present.\n"
        "   Resolve <<<<<<< markers, then run: uv sync && make check"
    ),
    "update.version_updated": ("   Updated __aegis_version__ to {version}"),
    "update.success": "Update completed successfully!",
    "update.partial_success": (
        "Update completed with some post-generation task failures"
    ),
    "update.partial_detail": ("   Some setup tasks failed. See details above."),
    "update.local_template_pinned": "This project's _src_path now points at {path}, which exists only on this machine. Set it back to {url} before committing, or updates fail everywhere else.",
    "update.next_steps": "Next Steps:",
    "update.next_review": "   1. Review changes: git diff",
    "update.next_conflicts": "   2. Check for conflicts (<<<<<<< markers or *.rej files)",
    "update.next_test": "   3. Run tests: make check",
    "update.next_commit": ("   4. Commit changes: git add . && git commit"),
    "update.notice_header": "Before you deploy:",
    "update.notice_env_renamed": "   .env sets {name}, which Settings no longer declares (boot would fail): {replacement}",
    "update.notice_env_removed": "   .env sets {name}, which Settings no longer declares (boot would fail): remove it",
    "update.notice_env_stale_default": "   .env keeps the old default for {name}: {replacement}",
    "update.notice_behavior": "   Since {since}: {message}",
    "update.notice_restore": "      To keep the previous behavior: {restore}",
    "update.help_opt_finish": "Finish a previous update that stopped on conflicts: run post-generation tasks and advance the template version",
    "update.finish_resuming": "Resuming the update to {ref} that stopped on conflicts...",
    "update.finish_nothing": "No conflicted update pending - nothing to finish",
    "update.finish_blocked": "{count} file(s) still contain conflicts. Resolve them, then run: {cmd}",
    "update.target_unresolved": "Cannot resolve {ref} to a commit, so the update could not record where it left the project. Use a tag, a branch or a full commit SHA.",
    "update.finish_done": "Update finished!",
    "update.next_finish": "   5. After resolving conflicts: aegis update --finish",
    "update.failed": "Update failed: {error}",
    "update.rollback_prompt": "Rollback to previous state?",
    "update.manual_rollback": "Manual rollback: git reset --hard {tag}",
    "update.troubleshooting": "Troubleshooting:",
    "update.troubleshoot_clean": ("   - Ensure you have a clean git tree"),
    "update.troubleshoot_version": ("   - Check that the version/commit exists"),
    "update.troubleshoot_docs": ("   - Review Copier documentation for update issues"),
    # ── Ingress command ────────────────────────────────────────────────
    "ingress.title": "Aegis Stack - Enable Ingress TLS",
    "ingress.project": "Project: {path}",
    "ingress.not_found": ("Ingress component not found. Adding it first..."),
    "ingress.add_confirm": "Add the ingress component?",
    "ingress.add_failed": ("Failed to add ingress component: {error}"),
    "ingress.added": "Ingress component added.",
    "ingress.tls_already": "TLS is already enabled on this project.",
    "ingress.domain_label": "   Domain: {domain}",
    "ingress.acme_email": "   ACME email: {email}",
    "ingress.domain_prompt": (
        "Domain name (e.g., example.com, or empty for IP-based routing)"
    ),
    "ingress.email_reuse": "Using existing email for ACME: {email}",
    "ingress.email_prompt": "Email for Let's Encrypt notifications",
    "ingress.email_required": (
        "Error: --email is required for TLS (needed for Let's Encrypt)"
    ),
    "ingress.tls_config": "TLS Configuration:",
    "ingress.domain_none": ("   Domain: (none - IP/PathPrefix routing)"),
    "ingress.tls_confirm": "Enable TLS with this configuration?",
    "ingress.enabling": "Enabling TLS...",
    "ingress.updated_file": "   Updated: {file}",
    "ingress.created_file": "   Created: {file}",
    "ingress.success": "TLS enabled successfully!",
    "ingress.available_at": ("   Your app will be available at: https://{domain}"),
    "ingress.https_configured": ("   HTTPS is now configured with Let's Encrypt"),
    "ingress.next_steps": "Next steps:",
    "ingress.next_deploy": "   1. Deploy with: aegis deploy",
    "ingress.next_ports": ("   2. Ensure ports 80 and 443 are open on your server"),
    "ingress.next_dns": (
        "   3. Point your DNS A record for {domain} to your server IP"
    ),
    "ingress.next_certs": ("   Certificates will be auto-provisioned on first request"),
    # ── Deploy commands ────────────────────────────────────────────────
    "deploy.no_config": (
        "No deploy configuration found. Run 'aegis deploy-init' first."
    ),
    "deploy.init_saved": ("Deploy configuration saved to {file}"),
    "deploy.init_host": "   Host: {host}",
    "deploy.init_user": "   User: {user}",
    "deploy.init_path": "   Path: {path}",
    "deploy.init_docker_context": "   Docker Context: {context}",
    "deploy.prompt_host": "Server IP or hostname",
    "deploy.init_gitignore": (
        "Note: Consider adding .aegis/ to .gitignore to avoid committing deploy config"
    ),
    "deploy.setup_title": "Setting up server at {target}...",
    "deploy.checking_ssh": "Checking SSH connectivity...",
    "deploy.adding_host_key": "Adding server to known_hosts...",
    "deploy.ssh_keyscan_failed": ("Failed to scan SSH host key: {error}"),
    "deploy.ssh_failed": "SSH connection failed: {error}",
    "deploy.copying_script": "Copying setup script to server...",
    "deploy.copy_failed": "Failed to copy setup script",
    "deploy.running_setup": ("Running server setup (this may take a few minutes)..."),
    "deploy.setup_failed": "Server setup failed",
    "deploy.setup_script_missing": ("Server setup script not found: {path}"),
    "deploy.setup_script_hint": (
        "Make sure your project was created with the ingress component."
    ),
    "deploy.setup_complete": "Server setup complete!",
    "deploy.setup_verify": "Verifying installation:",
    "deploy.setup_verify_docker": "  Docker: {version}",
    "deploy.setup_verify_compose": "  Docker Compose: {version}",
    "deploy.setup_verify_uv": "  uv: {version}",
    "deploy.setup_verify_app_dir": "  App Directory: {path}",
    "deploy.setup_next": ("Next: Run 'aegis deploy' to deploy your application"),
    # ── deploy-setup --public-key ──
    "deploy.pubkey_missing": "Public key file not found: {path}",
    "deploy.installing_pubkey": (
        "Installing public key into {user}'s authorized_keys..."
    ),
    "deploy.pubkey_install_failed": "Failed to install public key: {error}",
    "deploy.pubkey_installed": "  Public key installed",
    # ── deploy-cd-setup ──
    "deploy.cd_gh_not_installed": (
        "GitHub CLI (gh) is not installed. Install it from https://cli.github.com/"
    ),
    "deploy.cd_gh_not_authed": (
        "GitHub CLI is not authenticated. Run 'gh auth login' first."
    ),
    "deploy.cd_repo_not_detected": (
        "Could not detect GitHub repo from 'git remote get-url origin'. "
        "Pass --repo OWNER/NAME explicitly."
    ),
    "deploy.cd_already_configured": (
        "CD is already configured for this project (key fingerprint: "
        "{fingerprint}). Use --force to rotate."
    ),
    "deploy.cd_secret_exists": (
        "GitHub Actions secrets already exist: {names}. Use --force to overwrite."
    ),
    "deploy.cd_workflow_exists": (
        "Workflow already exists at {path}. Use --force to overwrite."
    ),
    "deploy.cd_title": ("Setting up GitHub Actions CD for {repo} → {target}..."),
    "deploy.cd_plan_header": "Plan:",
    "deploy.cd_plan_keygen": (
        "  1. Generate dedicated ed25519 deploy key (no passphrase)"
    ),
    "deploy.cd_plan_install": (
        "  2. Install public key in {user}@{host}:~/.ssh/authorized_keys"
    ),
    "deploy.cd_plan_secrets": (
        "  3. Push DEPLOY_SSH_KEY / DEPLOY_HOST / DEPLOY_USER / DEPLOY_CONFIG to {repo} secrets"
    ),
    "deploy.cd_plan_workflow": "  4. Scaffold {path}",
    "deploy.cd_dry_run": "Dry run; no changes made.",
    "deploy.cd_generating_key": "Generating ed25519 deploy key...",
    "deploy.cd_keygen_failed": "ssh-keygen failed: {error}",
    "deploy.cd_installing_pubkey": ("Installing public key on {user}@{host}..."),
    "deploy.cd_install_failed": "Failed to install public key: {error}",
    "deploy.cd_pushing_secrets": "Pushing secrets to {repo}...",
    "deploy.cd_secret_failed": "Failed to set secret {name}: {error}",
    "deploy.cd_writing_workflow": "Writing {path}...",
    "deploy.cd_kept_key": "  Private key copy saved to {path}",
    "deploy.cd_complete": "GitHub Actions CD configured!",
    "deploy.cd_fingerprint": "  Deploy key fingerprint: {fingerprint}",
    "deploy.cd_next_commit": "  Next: commit {path} and push.",
    "deploy.cd_next_env": "  To ship the env from Actions too: aegis deploy-cd-env",
    "deploy.cd_next_run": ("  Then trigger a deploy from the Actions tab on GitHub."),
    "deploy.cd_key_discarded": (
        "Note: the private key was sent to GitHub secrets and discarded "
        "locally. GitHub secrets are write-only — you can't retrieve it later."
    ),
    "deploy.cd_key_recover_hint": (
        "  To keep a local copy on future setup, pass --keep-key PATH. "
        "To rotate and save a copy now, run: aegis deploy-cd-setup --force "
        "--keep-key PATH"
    ),
    "deploy.deploying": "Deploying to {host}...",
    "deploy.creating_backup": "Creating backup {timestamp}...",
    "deploy.backup_failed": "Failed to create backup: {error}",
    "deploy.backup_db": "Backing up PostgreSQL database...",
    "deploy.backup_db_neon": "Database is managed by Neon (branches / point-in-time restore); skipping local backup",
    "deploy.backup_db_failed": (
        "Warning: Database backup failed, continuing without it"
    ),
    "deploy.backup_created": "Backup created: {timestamp}",
    "deploy.backup_pruned": "Pruned old backup: {name}",
    "deploy.backup_sqlite": "Snapshotting SQLite database...",
    "deploy.backup_sqlite_failed": (
        "Warning: SQLite snapshot failed; this backup may not hold the database"
    ),
    "deploy.backup_storage_failed": "Warning: Object storage backup failed",
    "deploy.env_unsafe": "{file} would put the app online unprotected. Fix {settings} there (AUTH_ENABLED=true, APP_ENV=prod, a new SECRET_KEY from openssl rand -hex 32), then deploy again; .env.deploy.example explains each.",
    "deploy.disk_low": "Only {free}GB free on {host}, need {need}GB. Reclaim with: docker image prune -af && docker builder prune -af",
    "deploy.pruning": "Reclaiming Docker disk (dangling images + old build cache)...",
    "deploy.prune_failed": "Could not reclaim Docker disk; the deploy itself succeeded.",
    "deploy.no_existing": ("No existing deployment found, skipping backup"),
    "deploy.syncing": "Syncing files to server...",
    "deploy.mkdir_failed": ("Failed to create remote directory '{path}'"),
    "deploy.sync_failed": "Failed to sync files",
    "deploy.sync_deleted": "Removed {count} path(s) from the server that the project does not ship (keep server-only ones with server.keep in .aegis/deploy.yml):",
    "deploy.copying_env": "Copying {file} to server as .env...",
    "deploy.env_copy_failed": "Failed to copy .env file",
    "deploy.stopping": "Stopping existing services...",
    "deploy.building": "Building and starting services on server...",
    "deploy.start_failed": "Failed to start services",
    "deploy.auto_rollback": "Auto-rolling back to previous version...",
    "deploy.health_waiting": "Waiting for containers to stabilize...",
    "deploy.health_attempt": ("Health check attempt {n}/{total}..."),
    "deploy.health_passed": "Health check passed",
    "deploy.health_retry": ("Health check failed, retrying in {interval}s..."),
    "deploy.health_all_failed": "All health check attempts failed",
    "deploy.rolled_back": "Rolled back to backup {timestamp}",
    "deploy.rollback_failed": ("Rollback failed! Manual intervention required."),
    "deploy.health_failed_hint": (
        "Deploy completed but health check failed. Check logs with: aegis deploy-logs"
    ),
    "deploy.complete": "Deployment complete!",
    "deploy.rolling_starting": "Rolling deploy to {host}...",
    "deploy.rolling_building": "Building webserver image...",
    "deploy.rolling_migrating": (
        "Bringing the database up to the new code before anything restarts..."
    ),
    "deploy.rolling_migrate_failed": (
        "The database could not be brought up to the new code; nothing was "
        "restarted and the old code is still serving. See the output above."
    ),
    "deploy.rolling_pausing": "Pausing worker queue...",
    "deploy.rolling_pause_failed": (
        "Could not SET pause flag; workers may get SIGTERMed mid-job."
    ),
    "deploy.rolling_draining": ("Waiting up to {seconds}s for workers to drain..."),
    "deploy.rolling_drain_timeout": (
        "Workers did not drain in time. Pause flag cleared; aborting."
    ),
    "deploy.rolling_recreating": "Recreating: {services}",
    "deploy.rolling_webserver": (
        "Rolling webserver: starting a new replica and polling health "
        "(up to {seconds}s)..."
    ),
    "deploy.rolling_rollout_failed": (
        "Rolling webserver swap failed; the previous container is still serving."
    ),
    "deploy.rolling_complete": "Rolling deploy complete!",
    "deploy.app_running": ("   Application running at: {url}"),
    "deploy.overseer": ("   Overseer dashboard: {url}"),
    "deploy.overseer_allowlist": "   (Traefik admits only private networks to it: add your IP to ADMIN_IP_ALLOWLIST in .env and redeploy to open it)",
    "deploy.record_failed": "   Not recorded on the server (its History): {error}",
    "deploy.view_logs": "   View logs: aegis deploy-logs",
    "deploy.check_status": "   Check status: aegis deploy-status",
    "deploy.backup_complete": "Backup complete!",
    "deploy.creating_backup_on": "Creating backup on {host}...",
    "deploy.no_backups": "No backups found.",
    "deploy.backups_header": ("Backups on {host} ({count} total):"),
    "deploy.col_timestamp": "Timestamp",
    "deploy.col_size": "Size",
    "deploy.col_database": "Database",
    "deploy.rollback_hint": (
        "Rollback with: aegis deploy-rollback --backup <timestamp>"
    ),
    "deploy.no_backups_available": "No backups available.",
    "deploy.rolling_back": ("Rolling back to backup {backup} on {host}..."),
    "deploy.server_unread": "Could not read the server: {error}",
    "deploy.rollback_not_found": "Backup not found: {timestamp}",
    "deploy.rollback_stopping": "Stopping services...",
    "deploy.rollback_restoring": ("Restoring files from backup {timestamp}..."),
    "deploy.rollback_restore_failed": ("Failed to restore files: {error}"),
    "deploy.rollback_data_failed": "Failed to restore data: {error}",
    "deploy.rollback_db": "Restoring database...",
    "deploy.rollback_db_neon": "Database recovery is managed by Neon (branches / point-in-time restore); skipping local restore",
    "deploy.rollback_pg_wait": "Waiting for PostgreSQL to be ready...",
    "deploy.rollback_pg_timeout": (
        "PostgreSQL did not become ready, attempting restore anyway"
    ),
    "deploy.rollback_no_dump": "Backup {timestamp} holds no database dump: the database stays as it is",
    "deploy.rollback_dump_partial": "The database dump in backup {timestamp} is incomplete, so nothing was rolled back. Pick another one: aegis deploy-backups",
    "deploy.rollback_dump_failed": "Could not restore the database, which is as it was before the rollback: {error}",
    "deploy.rollback_starting": "Starting services...",
    "deploy.rollback_start_failed": ("Failed to start services after rollback"),
    "deploy.rollback_complete": "Rollback complete!",
    "deploy.rollback_failed_final": "Rollback failed!",
    "deploy.status_header": "Service status on {host}:",
    "deploy.stop_stopping": "Stopping services...",
    "deploy.stop_success": "Services stopped",
    "deploy.stop_failed": "Failed to stop services",
    "deploy.restart_restarting": "Restarting services...",
    "deploy.restart_success": "Services restarted",
    "deploy.restart_failed": "Failed to restart services",
    # ── Shared CLI help text ───────────────────────────────────────────
    "common.help_project_path_full": (
        "Path to the Aegis Stack project (default: current directory)"
    ),
    "common.help_project_path": ("Path to the project (default: current directory)"),
    "common.help_yes": "Skip confirmation prompt",
    "common.help_yes_plural": "Skip confirmation prompts",
    "common.help_interactive_components": "Use interactive component selection",
    "common.help_interactive_services": "Use interactive service selection",
    "common.help_force": "Force through version mismatch warnings",
    "common.experimental": "experimental",
    # ── init CLI help ──────────────────────────────────────────────────
    "init.help_arg_name": "Name of the new Aegis Stack project to create",
    "init.help_opt_components": (
        "Comma-separated list of components (redis,worker,scheduler,database)"
    ),
    "blueprints.title": "AVAILABLE BLUEPRINTS",
    "blueprints.none_available": "No blueprints available.",
    "blueprints.includes": "Includes: {names}",
    "blueprints.usage_hint": "Start a project from one:",
    "init.help_opt_from": (
        "Initialize from an existing .copier-answers.yml file or project directory"
    ),
    "init.from_answers_conflict": (
        "Cannot combine --from with --components, --services, or --blueprint"
    ),
    "init.from_answers_inside_target": (
        "Choose a different destination. Overwriting this folder would delete the source answers."
    ),
    "init.from_answers_missing": "Answers file not found: {path}",
    "init.from_answers_invalid": "Could not read answers file '{path}': {error}",
    "init.from_answers_source": "Answers File:",
    "init.from_answers_plugins": (
        "The source answers file listed plugins that are not installed automatically. "
        "Add them afterwards with:"
    ),
    "init.help_opt_blueprint": (
        "Start from a named blueprint (a preset component/service selection)"
    ),
    "init.unknown_blueprint": "Unknown blueprint: {name}. Available: {available}",
    "init.help_opt_python": (
        "Python version for generated project (3.11, 3.12, 3.13, or 3.14)"
    ),
    "init.help_opt_force": "Overwrite existing directory if it exists",
    "init.help_opt_directory": (
        "Directory to create the project in (default: current directory)"
    ),
    "init.help_opt_template_version": (
        "Generate from specific template version (tag, commit, or branch)"
    ),
    "init.help_opt_no_llm_sync": (
        "Skip LLM catalog sync after project generation (AI service only)"
    ),
    "init.help_opt_dev": (
        "Dev mode: read templates from working tree (uncommitted changes)"
    ),
    "init.help_opt_services": (
        "Services: {services}. AI options: ai[framework,backend,providers] "
        "where framework={frameworks}, backend={backends}, "
        "providers={providers}"
    ),
    # ── add CLI help ───────────────────────────────────────────────────
    "add.help_arg_components": (
        "Comma-separated list of components to add (scheduler,worker,database)"
    ),
    "add.help_opt_scheduler_backend": (
        "Scheduler backend: 'memory' (default), 'sqlite', or 'postgres' "
        "(the latter two enable persistence; must match the database engine)"
    ),
    # ── update CLI help ────────────────────────────────────────────────
    "update.help_opt_to_version": "Update to specific version (default: latest)",
    "update.help_opt_dry_run": "Preview changes without applying",
    "update.help_opt_template_path": (
        "Use custom template path instead of installed version"
    ),
    # ── remove CLI help ────────────────────────────────────────────────
    "remove.help_arg_components": (
        "Comma-separated list of components to remove (scheduler,worker,database)"
    ),
    # ── add-service CLI help ───────────────────────────────────────────
    "add_service.help_arg_services": (
        "Comma-separated list of services to add (auth,ai)"
    ),
    # ── remove-service CLI help ────────────────────────────────────────
    "remove_service.help_arg_services": (
        "Comma-separated list of services to remove (auth,ai,comms)"
    ),
    # ── ingress CLI help ───────────────────────────────────────────────
    "ingress.help_opt_domain": ("Domain name for TLS certificate (e.g., example.com)"),
    "ingress.help_opt_email": "Email for Let's Encrypt certificate notifications",
    # ── deploy CLI help ────────────────────────────────────────────────
    "deploy.help_opt_host": "Server IP address or hostname",
    "deploy.help_opt_user": "SSH user for deployment",
    "deploy.help_opt_path": "Deployment path on server",
    "deploy.help_opt_public_key": (
        "Path to a public key to install in the deploy user's authorized_keys "
        "(idempotent). Use this so you don't have to ssh-copy-id by hand "
        "before deploying."
    ),
    "deploy.help_opt_build": "Build images before deploying",
    "deploy.help_opt_backup": "Create backup before deploying",
    "deploy.help_opt_health": "Run health check after deploying",
    "deploy.help_opt_rolling": (
        "Deploy without downtime: back up, bring the database up to the new "
        "code, pause the worker queue so in-flight jobs finish, then swap the "
        "webserver for a healthy new replica. Additive migrations only."
    ),
    "deploy.help_opt_drain_timeout": (
        "Seconds to wait for workers to drain after pausing the queue "
        "during a rolling deploy (default: 90)."
    ),
    "deploy.help_opt_rollout_timeout": (
        "Runaway-guard ceiling in seconds for the new webserver to become "
        "healthy during a rolling deploy. The container's own HEALTHCHECK "
        "budget (start_period + retries x interval) normally decides the "
        "outcome; this is just a hard cap (default: 900)."
    ),
    "deploy.help_opt_rollback_backup": (
        "Backup timestamp to rollback to (default: latest)"
    ),
    "deploy.help_opt_logs_follow": "Follow log output",
    "deploy.help_opt_logs_service": "Show logs for specific service",
    "deploy.help_opt_shell_service": "Service to connect to",
    "deploy.help_arg_exec_command": "Command to run inside the container (after --).",
    "deploy.upload_not_sqlite": "Only a SQLite database can be uploaded; this project's is not.",
    "deploy.upload_snapshot": "Snapshotting this machine's database...",
    "deploy.upload_no_snapshot": "Could not read this machine's database: start its stack (make serve) and try again. The server was not touched.",
    "deploy.upload_backup_failed": "Could not back the server up, so its database was not replaced.",
    "deploy.upload_restoring": "Replacing the server's database...",
    "deploy.upload_refused": "The upload was refused, and the server keeps its own database: {error}",
    "deploy.upload_start_failed": "The database is in place, but the stack did not start: aegis deploy-logs says why.",
    "deploy.upload_done": "This machine's database is on {host}.",
    "deploy.upload_confirm": "Replace the database on {host} with this machine's? The server's is backed up first.",
    "deploy.drill_no_image": "Could not find this project's webserver image: start its stack (make serve) and try again.",
    "deploy.drill_restoring": "Restoring the newest off-site copy on this machine...",
    "deploy.drill_checking": "Checking the restored copy with the app's own code...",
    "deploy.drill_passed": "The newest off-site copy restores, and every check passed.",
    "deploy.drill_no_copy": "The off-site repository holds no copy yet: the first leaves at 02:30.",
    "deploy.drill_not_sqlite": "Only a SQLite project can rehearse a restore; this project's database is not SQLite.",
    "deploy.drill_not_emptied": "Could not empty {path}, which holds the restored copy; remove it by hand: {error}",
    "deploy.upload_sent": "Sent {sent:.1f} of {total:.1f} MB...",
    "deploy.storage_check_failed": "The server did not answer `storage check`: {error}",
    "deploy.storage_cannot_check": "The server cannot list the stored files it lacks (its project predates `storage check`). Update the project and deploy, then run aegis deploy-upload-storage.",
    "deploy.storage_copying": "Copying the {count} stored files the server's database names and it lacks...",
    "deploy.storage_no_pack": "Could not read this machine's stored files: start its stack (make serve) and try again. The server was not touched.",
    "deploy.storage_refused": "The server refused the files: {error}",
    "deploy.storage_still_missing": "{count} stored files the server's database names are still missing, here too:\n{keys}",
    "deploy.storage_done": "Every stored file the server's database names is on {host}.",
    "provision.help_opt_data": "local: after the first deploy, copy this machine's database to the server (SQLite)",
    "provision.help_opt_resume": "only carry on a provision that stopped part way; never start a new server",
    "deploy.exec_no_command": "No command given. Put it after --, e.g. aegis deploy-exec -- alembic current",
    "deploy.help_opt_gh_repo": (
        "GitHub repo as owner/name (default: auto-detect from git remote origin)"
    ),
    "deploy.help_opt_gh_merge": "Also deploy each merge to main, once CI passes",
    "deploy.help_opt_gh_tags": (
        "Also trigger the deploy workflow on pushes to v* tags"
    ),
    "deploy.help_opt_gh_overwrite": (
        "Overwrite existing GitHub secrets and deploy.yml workflow"
    ),
    "deploy.help_opt_dry_run": "Print planned actions without making any changes",
    "deploy.help_opt_cd_env_file": "The env file to push (default: .env.deploy)",
    "deploy.cd_env_not_set_up": "CD is not set up for this project. Run 'aegis deploy-cd-setup' first.",
    "deploy.cd_env_missing": "{path} not found. Put the production env there, or pass --env-file PATH.",
    "deploy.cd_env_pushed": "Pushed {file} to {repo} as {name}. The next deploy from Actions ships it.",
    "deploy.help_opt_local_key_path": (
        "Path to copy the generated private key to before cleanup. "
        "Default: no local copy (the key only lives in GitHub secrets)."
    ),
    # ── plugins CLI (typer.Typer + commands) ───────────────────────────
    "plugins.help": "Inspect installed Aegis plugins and search the registry",
    "plugins.cannot_read_answers": (
        "Could not read {path}: {error}. Compat checks will be skipped."
    ),
    # `aegis plugins list`
    "plugins.help_list": (
        "List installed plugins and their compatibility with this project."
    ),
    "plugins.help_opt_list_project_path": (
        "Project to evaluate compat against (defaults to cwd if it's an Aegis project)."
    ),
    "plugins.help_opt_list_verbose": "Show description column.",
    "plugins.section_in_tree": "In-tree (first-party)",
    "plugins.section_external": "External plugins",
    "plugins.col_name": "Name",
    "plugins.col_version": "Version",
    "plugins.col_kind": "Kind",
    "plugins.col_description": "Description",
    "plugins.col_status": "Status",
    "plugins.no_external_installed": (
        "No external plugins installed. "
        "Install one with: pip install aegis-stack-<name>"
    ),
    # `aegis plugins info`
    "plugins.help_info": "Show detailed information about a single plugin.",
    "plugins.help_arg_info_name": "Plugin name (e.g. 'auth', 'scraper')",
    "plugins.help_opt_info_project_path": "Project to evaluate compat against.",
    "plugins.not_installed_named": "No plugin named '{name}' is installed.",
    "plugins.available_list": "Available: {names}",
    "plugins.label_first_party": "(first-party)",
    "plugins.label_verified": "(verified)",
    "plugins.label_unverified": "(community, unverified)",
    "plugins.label_kind": "Kind:",
    "plugins.label_type": "Type:",
    "plugins.label_requires_components": "Requires comp:",
    "plugins.label_recommends_components": "Recommends:",
    "plugins.label_requires_services": "Requires svcs:",
    "plugins.label_requires_plugins": "Requires plug:",
    "plugins.label_conflicts": "Conflicts:",
    "plugins.label_python_deps": "Python deps:",
    "plugins.label_worker_queues": "Worker queues:",
    "plugins.label_agent_tools": "Agent tools:",
    "plugins.label_docker_packages": "System packages:",
    "plugins.label_docker_steps": "Build steps:",
    "plugins.deps_more": "(+{count} more)",
    "plugins.section_options": "Options",
    "plugins.option_choices": "choices:",
    "plugins.option_default": "default:",
    "plugins.option_auto_requires": "(has auto_requires)",
    "plugins.info_files": "Files: {files}   Migrations: {migrations}",
    "plugins.info_cli": "Project CLI: {project}   aegis CLI: {aegis}",
    "plugins.cli_none": "none",
    "plugins.section_compat": "Compat",
    # `aegis plugins update`
    "plugins.help_update": (
        "Re-render an installed plugin's templates at its currently "
        "pip-installed version."
    ),
    "plugins.help_arg_update_name": (
        "Plugin to update. Required unless --all is given."
    ),
    "plugins.help_opt_update_all": (
        "Update every plugin currently in this project's _plugins."
    ),
    "plugins.help_opt_update_force": (
        "Apply the update even when the new plugin version's aegis_version "
        "constraint excludes the running CLI."
    ),
    "plugins.update_need_target": "Pass a plugin name or use --all.",
    "plugins.update_either_not_both": ("Pass either a plugin name OR --all, not both."),
    "plugins.update_no_plugins_installed": (
        "No plugins are installed in this project."
    ),
    "plugins.update_not_in_project": (
        "Plugin '{name}' is not installed in this project."
    ),
    "plugins.update_use_list_hint": (
        "Use `aegis plugins list` to see what's available, and "
        "`aegis add <name>` to install."
    ),
    "plugins.update_not_pip_installed": (
        "Plugin '{name}' is in the project's _plugins list but not currently "
        "pip-installed; run `pip install {dist}` first."
    ),
    "plugins.update_already_at": "{name} (already at {version})",
    "plugins.local_changes_replaced": (
        "Replaced {count} locally-modified file(s) owned by '{name}'. "
        "Plugin files are re-rendered on install; your previous versions "
        "were saved to {path}"
    ),
    "plugins.update_forcing": ("Forcing update despite version mismatch: {error}"),
    "plugins.update_progress": "Updating plugin: {name} ({old} → {new})",
    "plugins.update_confirm_apply": "Apply update to '{name}'?",
    "plugins.update_skipped_by_user": "{name} (skipped by user)",
    "plugins.update_legacy_strings": (
        "Skipping legacy string-shaped _plugins entries: {entries}. "
        "Re-add them with `aegis add <name>` to upgrade to the current "
        "dict format."
    ),
    "plugins.update_summary_updated": "Updated: {count}",
    "plugins.update_summary_skipped": "Skipped: {count}",
    "plugins.update_summary_failed": "Failed: {count}",
    # `aegis plugins create`
    "plugins.help_create": "Scaffold a new aegis-stack-<name> Python package.",
    "plugins.help_arg_create_name": (
        "Plugin name (lowercase, no hyphens). Becomes the Python package "
        "aegis_stack_<name> and the install name aegis-stack-<name>."
    ),
    "plugins.help_opt_create_target": (
        "Parent directory the plugin scaffold lands inside."
    ),
    "plugins.help_opt_create_author": "Author string for pyproject.toml + README.",
    "plugins.help_opt_create_repository": "The plugin's own repo URL, for pyproject.toml.",
    "plugins.help_opt_create_description": "One-line plugin description.",
    "plugins.create_target_missing": "Target directory does not exist: {target}",
    "plugins.create_already_exists": "Directory already exists: {output}",
    "plugins.create_pick_different": (
        "Pick a different name or remove the existing directory."
    ),
    "plugins.create_starting": "Creating plugin: {name}",
    "plugins.create_label_target": "Target:",
    "plugins.create_label_author": "Author:",
    "plugins.create_label_description": "Description:",
    "plugins.create_default_marker": "(default)",
    "plugins.create_confirm": "Create the scaffold?",
    "plugins.create_cancelled": "Cancelled.",
    "plugins.create_success": "Created {count} files under {output}",
    "plugins.create_next_steps_header": "Next steps:",
    "plugins.create_next_steps_confirm_comment": ("confirm the plugin is discovered"),
    "plugins.create_next_steps_edit_comment": ("Edit {path} to add wiring"),
    # `aegis plugins search`
    "plugins.help_search": "Search the aegis-stack.io plugin directory.",
    "plugins.help_arg_search_keyword": "Optional keyword to search for",
    "plugins.search_failed": "Could not read the plugin directory: {error}",
    "plugins.search_browse": "Browse it at {url}",
    "plugins.search_no_results": "No plugins match '{keyword}'.",
    "plugins.search_empty": "No plugins are listed yet.",
    "plugins.search_title": "Plugins at {url}",
    "plugins.search_col_aegis": "Supports",
    "plugins.search_verified": "verified",
    "plugins.search_community": "community",
    "plugins.search_installed": "installed",
    "plugins.search_install_header": "To add one:",
    # ── Guided setup (aegis init full-screen flow) ──────────
    "guided.welcome.title": "AEGIS STACK",
    "guided.welcome.tagline": "Production-ready Python apps from day one.",
    "guided.welcome.body": "This guided setup walks through each building block with a short explanation so you can decide what your project needs. Pick only what you want now; everything can be added later with 'aegis add'.",
    "guided.corestack.title": "INCLUDED IN EVERY PROJECT",
    "guided.corestack.body": "Every Aegis project starts with these two, wired together and ready to run.",
    "guided.sidebar.components": "COMPONENTS",
    "guided.sidebar.services": "SERVICES",
    "guided.prompt.inference_placement": "Where does the local model server run?",
    "guided.prompt.inference_speech": "Run a speech server beside it?",
    "guided.prompt.inference_hearing": "Run a hearing server beside it?",
    "guided.prompt.inference_embeddings": "Run an embeddings server beside it?",
    "guided.prompt.worker_backend": "Pick a worker backend",
    "guided.prompt.scheduler_backend": "Scheduler persistence: keep job history across restarts?",
    "guided.prompt.database_engine": "Database engine for {context}",
    "guided.prompt.postgres_provider": "PostgreSQL host for {context}",
    "guided.prompt.auth_level": "Authentication level",
    "guided.prompt.ai_framework": "AI framework",
    "guided.prompt.ai_providers": "AI providers: pick any to wire in",
    "guided.prompt.ai_storage": "AI conversation storage",
    "guided.prompt.ai_rag": "Add RAG: chat grounded in your own docs and code?",
    "guided.prompt.ai_rag_embed": "Where does RAG embed?",
    "guided.prompt.ai_voice": "Add voice: text-to-speech and speech-to-text?",
    "guided.note.one_datastore": "One datastore per project: choosing an engine here sets the project database, shared by anything else that stores data.",
    "guided.note.one_database_host": "One database per project: this host serves everything that stores data.",
    "guided.multi.hint": "Check as many as you like, then pick Continue.",
    "guided.choice.add": "Add",
    "guided.choice.skip": "Skip",
    "guided.screen.add_question": "Add {name}?",
    "guided.screen.too_small": "Terminal too small. Resize to at least {w}x{h}.",
    "guided.review.title": "YOUR BUILD",
    "guided.review.files_pane": "COMPONENT FILES",
    "guided.review.deps_pane": "DEPENDENCIES",
    "guided.review.counts": "{files} component files · {deps} dependencies",
    "guided.building.title": "Building {name} …",
    "guided.building.preparing": "Preparing …",
    "guided.building.note": "This can take a minute or two; uv does the heavy lifting.",
    "guided.hint.building": "building …",
    "guided.done.ready": "{name} is ready",
    "guided.done.body": "Project generated and dependencies installed.",
    "guided.done.next_steps": "NEXT STEPS",
    "guided.done.project_structure": "PROJECT STRUCTURE",
    "guided.done.recreate": "RECREATE THIS STACK ANYTIME",
    "guided.done.copy_note": "Press c to copy; the full command also prints below after you finish.",
    "guided.done.copied": "Copied to clipboard ✓",
    # ── Guided setup: nav chrome + component/service blurbs ──
    "guided.choice.continue": "Continue",
    "guided.header.label": "guided setup",
    "guided.hint.move": "move",
    "guided.hint.select": "select",
    "guided.hint.toggle": "toggle",
    "guided.hint.back": "back",
    "guided.hint.begin": "begin",
    "guided.hint.build": "build",
    "guided.hint.next": "next",
    "guided.hint.finish": "finish",
    "guided.hint.quit": "quit",
    "guided.hint.services": "skip to services",
    "guided.hint.copy": "copy command",
    "guided.hint.deps": "deps",
    "guided.hint.files": "files",
    "guided.review.core": "Core:",
    "guided.review.infrastructure": "Infrastructure:",
    "guided.review.web_frontend": "Web frontend:",
    "guided.review.services": "Services:",
    "guided.review.auto": "auto",
    "guided.review.build": "Build {name}",
    "guided.review.more": "… +{n} more",
    "guided.screen.requires": "Requires:",
    "guided.screen.added_automatically": "(added automatically)",
    "guided.screen.pairs": "Pairs well with:",
    "guided.screen.docs": "Docs:",
    "component.backend.long": "A FastAPI application serving your API, async from the ground up: typed routes, automatic OpenAPI docs, health checks, and a test suite already covering all of it.",
    "component.frontend.long": "A Flet dashboard showing live system health and the status of every component you pick here, ready to grow into your own views. Python end to end, no JavaScript build chain.",
    "component.worker.long": "Background task processing with your choice of backend: arq (the default), Dramatiq, or TaskIQ. Offload slow work like emails, exports, and third-party API calls so requests stay fast. Runs on Redis, which is added automatically.",
    "component.scheduler.long": "Background task scheduling and cron jobs using APScheduler. Run periodic work like cleanups, reports, and health checks on a schedule. Optional database persistence keeps job history and survives restarts.",
    "component.database.long": "Persistent storage with the SQLModel ORM, Alembic migrations, and connection pooling. SQLite gives you a zero-config file database for development; PostgreSQL is the production path. Most services build on this.",
    "component.redis.long": "In-memory data store used as a cache and message broker. Powers background job queues and pub/sub messaging between your services, and gives request handlers a fast shared cache.",
    "component.ingress.long": "Reverse proxy and traffic routing with Traefik: automatic service discovery, admin endpoint protection, and optional TLS via Let's Encrypt. The front door for deployments.",
    "component.observability.long": "Distributed tracing, metrics, and log correlation with Pydantic Logfire. Auto-instruments your application and adapts to whichever components you enable, so you can see what production is actually doing.",
    "component.inference.long": "Serves open-weight models from your own machine. Its engine (Ollama, llama.cpp's llama-server, or Splash on a Mac) runs on the host by default, where it already lives, and the app reaches it over host.docker.internal; pick docker to ship Ollama or llama.cpp as a container instead. The AI service's local provider of the same name pulls it in, and it stands alone for a model server with no AI service. A speech server (Kokoro-FastAPI) can run beside it, for ai[voice] to speak through, and an embeddings server for RAG; with no chat model server (inference[no_chat]) it runs only those.",
    "component.secrets.long": "Makes credentials writable without a restart: keys are stored encrypted in the database, read live by the webserver, worker and scheduler, and never shown again after saving (only their last four characters). A key set in .env still wins. Swap the backend later (Vault, a cloud secrets manager) without touching the code that reads keys.",
    "component.deploy.long": "Where the app runs, as a component: Docker Compose on a host today. Adds a socket proxy, the only container that touches the Docker socket, answering read-only queries (containers, stats, logs, disk) so the Overseer can show what is running without the webserver ever holding the socket.",
    "component.mcp.long": "Serves the app's own registered tools to an outside assistant (Claude Desktop, Claude Code, a local model) over MCP, through FastMCP. A client sees only the tools granted in MCP_TOOLS, and never a write; every call is recorded with the client that made it.",
    "component.browser.long": "A Chromium the app drives over Playwright's remote protocol, in its own container: pages that need JavaScript, sign-ins, a bot that joins a meeting. The app ships only the Playwright client; the browser and its system libraries stay in the container.",
    "component.runner.long": "A queue of work the app asks of a coding agent, and the runner that answers it: a process on any machine with the repository and the agent's login, which claims a run over the API with a token of its own, runs a headless command for it in a fresh worktree, and posts back what it printed. Meetings asks its questions of it; any service can.",
    "component.storage.long": "An S3 backend for the object store every stack already has: documents, chat attachments, anything addressed by its content hash. Talks to any S3-compatible endpoint; the dev stack ships SeaweedFS in a container. Switching from the filesystem is a byte copy, never a migration.",
    "component.htmx.long": "Server-rendered pages with Jinja2, htmx, and Alpine.js, styled with Tailwind and DaisyUI, served at / by the existing webserver alongside the Flet dashboard at /dashboard. Ships a generic landing page ready to grow into your own pages.",
    "service.auth.long": "Complete user management with JWT authentication, session cookies, and refresh-token rotation. Three levels: basic email/password, RBAC roles and permissions, or multi-tenant organizations. Includes registration, login, and an admin dashboard tab.",
    "service.ai.long": "A complete AI platform: multi-provider chat, an LLM catalog with roughly 2000 models, cost tracking with usage analytics, optional RAG for codebase-aware conversations, and optional voice (TTS/STT). Pick Pydantic AI or LangChain as the framework.",
    "service.comms.long": "Email, SMS, and voice calls using industry providers: Resend for email, Twilio for SMS and voice. Both have free tiers, so you can start without a credit card.",
    "service.insights.long": "Automated tracking of your project's adoption across GitHub, PyPI, Plausible Analytics, and Reddit. Collects on a schedule, stores history, and visualizes growth in the dashboard.",
    "service.payment.long": "Payment processing with Stripe: checkout sessions, subscriptions, webhooks, and refunds. Stripe's test mode needs no credit card, so you can build the full flow before going live.",
    "service.documents.long": "Durable storage for the paper an application accumulates: scans, statements, letters, forms. Bytes are addressed by their own content hash, so the same file uploaded twice is one document and one object, and moving to a bucket later is a copy rather than a migration.",
    "service.blog.long": "First-party Markdown publishing with database-backed posts, tags, drafts, and an editor UI in the dashboard. Import and export posts as plain Markdown with frontmatter.",
    # ── Guided setup: choice descriptions + build steps ──
    "guided.choice.name.in_memory": "In-memory",
    "guided.choice.scheduler.memory": "No persistence. Jobs reset on restart — skip if unsure.",
    "guided.choice.scheduler.sqlite": "Persist job history in a file database.",
    "guided.choice.scheduler.postgres": "Persist job history, production-grade.",
    "guided.choice.inference.docker": "Run it as a container in the project's compose stack.",
    "guided.choice.inference.host": "Use the one already running on this machine. The default.",
    "guided.choice.inference_speech.none": "No speech server. The default.",
    "guided.choice.inference_speech.kokoro_fastapi": "Text to speech for ai[voice], where the model server runs.",
    "guided.choice.inference_hearing.none": "No hearing server. The default.",
    "guided.choice.inference_hearing.speaches": "Speech to text for ai[voice] (Parakeet), in its own container.",
    "guided.choice.inference_embeddings.none": "No embeddings server. The default.",
    "guided.choice.inference_embeddings.embeddings": "RAG's embedding model in its own container (llama.cpp): no torch in the app.",
    "guided.choice.rag_embedding.out": "No embedding model, and no torch, in the app. The default.",
    "guided.choice.rag_embedding.in_app.label": "In the app",
    "guided.choice.rag_embedding.in_app": "A sentence-transformers model in the app's own process.",
    "guided.choice.worker.arq": "Simple, well-tested async worker with minimal configuration. Best for I/O-bound tasks. The default.",
    "guided.choice.worker.dramatiq": "Multi-process actor model. Best for CPU-bound tasks that benefit from multiple OS processes.",
    "guided.choice.worker.taskiq": "Async-native with per-queue brokers and Redis Streams transport with acknowledgements.",
    "guided.choice.db.sqlite": "Zero-config file database. Great for development.",
    "guided.choice.db.postgres": "Production-grade, pooled connections.",
    "guided.choice.db_provider.container": "Local postgres:16 container, dev and prod.",
    "guided.choice.db_provider.neon": (
        "Serverless Postgres: cloud in prod, local container in dev."
    ),
    "guided.choice.auth.basic": "Email and password with JWT sessions.",
    "guided.choice.auth.rbac": "Adds roles and permissions.",
    "guided.choice.auth.org": "Multi-tenant organizations.",
    "guided.choice.framework.pydantic_ai": "Typed and lightweight. The default.",
    "guided.choice.framework.langchain": "Large ecosystem, many integrations.",
    "guided.choice.storage.memory": "No history, nothing to set up.",
    "guided.choice.storage.sqlite": "Persistent chat history in a file database.",
    "guided.choice.storage.postgres": "Persistent and production-grade.",
    "guided.choice.provider.public.desc": "Free public endpoint",
    "guided.choice.provider.public.pricing": "Free, no API key",
    "guided.choice.provider.openai.desc": "GPT models",
    "guided.choice.provider.openai.pricing": "Paid",
    "guided.choice.provider.anthropic.desc": "Claude models",
    "guided.choice.provider.anthropic.pricing": "Paid",
    "guided.choice.provider.google.desc": "Gemini models",
    "guided.choice.provider.google.pricing": "Free tier (Flash only)",
    "guided.choice.provider.groq.desc": "Fast inference",
    "guided.choice.provider.groq.pricing": "Free tier",
    "guided.choice.provider.mistral.desc": "Open models",
    "guided.choice.provider.mistral.pricing": "Mostly paid",
    "guided.choice.provider.cohere.desc": "Enterprise focus",
    "guided.choice.provider.cohere.pricing": "Limited free",
    "guided.choice.provider.ollama.desc": "Local inference",
    "guided.choice.provider.ollama.pricing": "Free (local)",
    "build.step.render": "Rendering project files",
    "build.step.deps": "Installing dependencies",
    "build.step.env": "Environment configuration",
    "build.step.revisions": "Deriving revisions from models",
    "build.step.migrate": "Applying migrations",
    "build.step.llm": "Syncing LLM catalog",
    "build.step.format": "Formatting code",
    # ── Deploy provision ──────────────────────────────────────────────
    "provision.help_opt_provider": "Cloud provider to create the server in ({providers})",
    "provision.help_opt_size": "Server type (defaults: {sizes})",
    "provision.help_opt_region": "Provider location (defaults: {regions})",
    "provision.help_opt_domain": "Hostname to point at the server through its DNS provider (default: an sslip.io name)",
    "provision.help_opt_allowlist": "Networks that may reach the Overseer and admin paths, comma-separated (e.g. 203.0.113.9/32); stamped on the server at each deploy",
    "provision.bad_allowlist": "Not a network list: {value} (comma-separated, like 203.0.113.9/32)",
    "provision.help_opt_dns": "DNS provider for --domain: {providers} (default: the first whose keys are set)",
    "provision.help_opt_ssh_key": "Public key installed for root on the new server (default: the first of ~/.ssh/id_ed25519.pub, id_ecdsa.pub, id_rsa.pub)",
    "provision.no_ssh_key": "No SSH public key found in {dir} (looked for {names}). Pass one with --ssh-key.",
    "provision.help_opt_email": "Address Let's Encrypt registers the HTTPS certificate to (default: the project's author_email)",
    "provision.email_required": "HTTPS needs an email address for Let's Encrypt, and this project's author_email is still the placeholder. Pass one with --email.",
    "provision.unknown_provider": (
        "Unsupported provider: {provider}. Supported: {supported}"
    ),
    "provision.token_missing": (
        "Set {env} in your environment first. It is read at call time and never stored or printed."
    ),
    "provision.using_token": "Using {env} {masked}",
    "provision.already_ready": (
        "This project already has a provisioned server ({ip}). Run 'aegis deploy' to deploy, or 'aegis deploy-destroy' to remove it."
    ),
    "provision.resuming": "Resuming provisioning of {name}",
    "provision.price.hetzner": (
        "{size} in {region}: EUR {price}/month incl. VAT, plus Hetzner's IPv4 address fee"
    ),
    "provision.price.digitalocean": "{size} in {region}: USD {price}/month before tax",
    "provision.confirm": "Create this server in your {provider} account?",
    "provision.cancelled": "Cancelled. Nothing was created.",
    "provision.ssh_key_created": "Uploaded SSH key {id}",
    "provision.firewall_created": "Created cloud firewall {id} (in: SSH, HTTP, HTTPS)",
    "provision.server_created": (
        "Created server {id} at {ip} (recorded in .aegis/deploy.yml)"
    ),
    "provision.waiting_running": "Waiting for the server to start...",
    "provision.not_running": "The server did not reach 'running' in time.",
    "provision.waiting_ssh": "Waiting for SSH on {ip}...",
    "provision.ssh_timeout": "SSH on {ip} did not come up in time.",
    "provision.waiting_cloud_init": (
        "Waiting for server setup (cloud-init) to finish..."
    ),
    "provision.cloud_init_failed": (
        "Server setup (cloud-init) failed on {ip}. Inspect with: ssh root@{ip} cloud-init status --long"
    ),
    "provision.dns_created": "Created DNS record {hostname} -> {ip}",
    "provision.waiting_dns": "Waiting for {hostname} to resolve...",
    "provision.dns_timeout": "{hostname} did not resolve to the server in time.",
    "provision.ready": "Server ready at {hostname}. Handing off to 'aegis deploy'.",
    "provision.partial_title": (
        "Provisioning stopped. These resources exist in your account:"
    ),
    "provision.created_server": "server {id} '{name}' at {ip} ({size}, {region})",
    "provision.created_ssh_key": "SSH key {id}",
    "provision.created_firewall": "cloud firewall {id}",
    "provision.created_dns": "DNS A record {hostname}",
    "provision.offer_delete": "Delete them now?",
    "provision.cleanup_failed": "Cleanup failed: {error}",
    "provision.cleaned_up": "Deleted. Nothing from this run is left in your account.",
    "provision.resume_hint": (
        "Run 'aegis deploy-provision' again to resume, or 'aegis deploy-destroy' to delete them."
    ),
    "provision.nothing_to_destroy": (
        "No provisioned server is recorded in .aegis/deploy.yml."
    ),
    "provision.nothing_to_resume": "No provision stopped part way in .aegis/deploy.yml: nothing to resume, and no new server is started.",
    "provision.first_deploy_failed": "The first deploy failed; its output says why.",
    "provision.destroy_title": "This permanently deletes:",
    "provision.destroy_confirm": "Type the server name ({name}) to confirm",
    "provision.destroy_cancelled": "Name did not match. Nothing was deleted.",
    "provision.destroyed": (
        "Destroyed. The record in .aegis/deploy.yml is marked destroyed."
    ),
    "provision.help_opt_confirm": (
        "The server name, typed in advance: skips the prompt, and must still match"
    ),
    # ── Deploy agent ──────────────────────────────────────────────────
    "deploy_agent.no_redis": (
        "Waiting for the project's Redis at {url} ({error}). It answers once the stack is up (make serve); elsewhere, set REDIS_URL_LOCAL."
    ),
    "deploy_agent.listening": (
        "Listening for Overseer deploy requests on {url} (tokens here for: {providers}). Ctrl-C stops."
    ),
    "deploy_agent.stopping": "Stopped listening.",
    "deploy_agent.request": "{action}, asked by {by}",
    "deploy_agent.done": "{action} done",
    "deploy_agent.unreadable": "Skipped a request that could not be read.",
    "deploy_agent.no_provider": "Refused: no provider to use the request's token with.",
    "deploy_agent.no_history": "This project keeps no deploy history.",
    "deploy_agent.stale": (
        "This request waited {minutes} minutes for the deploy agent; ask again from the Overseer."
    ),
    "deploy_agent.price_changed": (
        "The price is now {price}, not the {confirmed} you confirmed. Nothing was created; get a new price."
    ),
    "deploy_agent.command_failed": "{command} failed (exit {code})",
    "deploy_agent.stopped": "The deploy agent stopped before this finished.",
    "deploy_agent.another": (
        "Another deploy agent (pid {pid}, in {root}) already listens for this project: stop it first."
    ),
}
