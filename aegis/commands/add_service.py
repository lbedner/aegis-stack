"""
Add service command implementation.

Adds services (auth, AI, etc.) to an existing Aegis Stack project using Copier's update mechanism.
"""

from pathlib import Path
from typing import Any

import typer

from ..cli import brand
from ..cli.utils import detect_scheduler_backend
from ..cli.validation import (
    validate_copier_project,
    validate_database_is_free,
    validate_git_repository,
)
from ..constants import (
    AIProviders,
    AnswerKeys,
    ComponentNames,
    Messages,
    StorageBackends,
)
from ..core import project_deps
from ..core.ai_service_parser import ai_delta, upgrade_inference
from ..core.component_utils import (
    extract_base_component_name,
    extract_base_service_name,
)
from ..core.components import COMPONENTS, CORE_COMPONENTS
from ..core.copier_manager import load_copier_answers
from ..core.copier_updater import (
    cleanup_backup_tag,
    create_backup_point,
    rollback_to_backup,
    validate_clean_git_tree,
)
from ..core.manual_updater import ManualUpdater
from ..core.migration_generator import (
    MIGRATION_SPECS,
)
from ..core.option_spec import (
    VariantConflictError,
    installed_delta,
    variant_answers,
)
from ..core.overseer_url import local_url
from ..core.plugins.compat import installed as installed_specs
from ..core.project_map import render_project_map
from ..core.selection import split_services
from ..core.service_resolver import ServiceResolver
from ..core.services import SERVICES, get_service_dependencies
from ..core.stack_rules import component_option_answers, rag_embedder
from ..core.template_generator import finance_answers
from ..core.version_compatibility import validate_version_compatibility
from ..i18n import lazy_t, t
from .add_service_finish import finish_add

_PROVIDER_API_KEY_ENV_VARS: dict[str, str] = {
    AIProviders.OPENAI: "OPENAI_API_KEY",
    AIProviders.ANTHROPIC: "ANTHROPIC_API_KEY",
    AIProviders.GOOGLE: "GOOGLE_API_KEY",
    AIProviders.GROQ: "GROQ_API_KEY",
    AIProviders.MISTRAL: "MISTRAL_API_KEY",
    AIProviders.COHERE: "COHERE_API_KEY",
}


def _print_ai_setup(project_slug: str, providers: list[str]) -> None:
    """Print numbered AI setup steps tailored to the selected providers."""
    brand.accent(f"\n{t('add_service.ai_setup')}", bold=True)
    step = 1
    if not providers:
        typer.echo(
            t(
                "add_service.ai_set_provider",
                env_var=typer.style("AI_PROVIDER", bold=True),
            )
        )
        step += 1
        key_vars = ["OPENAI_API_KEY"]
    else:
        key_vars = list(
            dict.fromkeys(
                _PROVIDER_API_KEY_ENV_VARS[p]
                for p in providers
                if p in _PROVIDER_API_KEY_ENV_VARS
            )
        )
    if key_vars:
        env_var = typer.style(", ".join(key_vars), bold=True)
        typer.echo(t("add_service.ai_set_api_key", step=step, env_var=env_var))
        step += 1
    cmd = typer.style(f"{project_slug} ai chat", bold=True)
    typer.echo(t("add_service.ai_test_cli", step=step, cmd=cmd))


def _translated_component_desc(name: str, fallback: str) -> str:
    """Get translated description for a component, with fallback."""
    key = f"component.{name}"
    result = t(key)
    return result if result != key else fallback


def _translated_service_desc(name: str, fallback: str) -> str:
    """Get translated description for a service, with fallback."""
    key = f"service.{name}"
    result = t(key)
    return result if result != key else fallback


def warn_experimental(services: list[str]) -> None:
    """One warning line per experimental service being added.

    A line, never a prompt: ``-y`` semantics and scripted installs are
    unchanged. Silent for an empty list.
    """
    for service in services:
        brand.warn(f"\n{t('add_service.experimental_warning', service=service)}")


def add_service_command(
    services: str | None = typer.Argument(
        None,
        help=lazy_t("add_service.help_arg_services"),
    ),
    interactive: bool = typer.Option(
        False,
        "--interactive",
        "-i",
        help=lazy_t("common.help_interactive_services"),
    ),
    project_path: str = typer.Option(
        ".",
        "--project-path",
        "-p",
        help=lazy_t("common.help_project_path_full"),
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help=lazy_t("common.help_yes")),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help=lazy_t("common.help_force"),
    ),
    finish: bool = typer.Option(
        False, "--finish", help=lazy_t("add_service.help_opt_finish")
    ),
) -> None:
    """
    Add services to an existing Aegis Stack project.

    This command uses Copier's update mechanism to add new services (auth, AI, etc.)
    to a project that was generated with 'aegis init'.

    Examples:

        - aegis add-service auth

        - aegis add-service auth,ai

        - aegis add-service auth --project-path ../my-project

    Note: This command only works with projects generated using Copier
    (the default since v0.2.0). Services may auto-add required components.
    """

    typer.echo(t("add_service.title"))
    typer.echo("=" * 50)

    # Resolve project path
    target_path = Path(project_path).resolve()

    # Validate it's a Copier project
    validate_copier_project(target_path, "add-service")

    typer.echo(t("add_service.project", path=target_path))

    if finish:
        finish_add(target_path)
        return

    # Before anything is written, and for the same reason ``add``,
    # ``remove`` and ``remove-service`` do it: this command installs the
    # CURRENT template's files into a project generated by an older one,
    # and only the files the new service happens to touch. A 0.12.1 CLI
    # on a 0.11.0 project installed today's ``app/cli/migrate_gen.py``
    # beside that project's 0.11.0 ``alembic/env.py`` - which has nothing
    # to do with auth, so nothing updated it - and the generator's
    # options could not reach alembic. Every migration then failed, and
    # the project was left holding the service's code and none of its
    # schema (2026-09-20).
    validate_version_compatibility(target_path, command_name="add-service", force=force)

    # Validate services argument or interactive mode
    if not interactive and not services:
        brand.error(t("add_service.error_no_args"), err=True)
        typer.echo(f"   {t('add_service.usage_hint')}", err=True)
        typer.echo(f"   {t('add_service.interactive_hint')}", err=True)
        raise typer.Exit(1)

    # Interactive mode
    if interactive:
        if services:
            brand.warn(t("add_service.interactive_ignores_args"))

        from ..cli.interactive import interactive_service_selection

        selected_services = interactive_service_selection(target_path)

        if not selected_services:
            brand.success(f"\n{t('add_service.no_selected')}")
            raise typer.Exit(0)

        # Convert to comma-separated string for existing logic
        services = ",".join(selected_services)

        # Auto-confirm in interactive mode
        yes = True

    # Verify project is in a git repository (required for Copier updates)
    validate_git_repository(target_path)
    # A failed add is undone by resetting to a backup point, which is only
    # safe when there is nothing uncommitted for the reset to take.
    is_clean, git_message = validate_clean_git_tree(target_path)
    if not is_clean:
        brand.error(git_message, err=True)
        typer.echo(f"   {t('add_service.commit_or_stash')}", err=True)
        raise typer.Exit(1)

    # Parse services (respecting bracket syntax like ai[langchain,sqlite])
    assert services is not None  # Already validated by check above
    selected_services = split_services(services)

    # Create mapping: full name -> base name (for bracket syntax like ai[langchain,sqlite])
    # This is done once and used throughout to keep things DRY
    service_base_map: dict[str, str] = {
        s: extract_base_service_name(s) for s in selected_services
    }

    # Load existing project configuration
    try:
        existing_answers = load_copier_answers(target_path)
    except Exception as e:
        brand.error(t("add_service.load_config_failed", error=e), err=True)
        raise typer.Exit(1)

    installed_services = {
        spec.name for spec in installed_specs(SERVICES.values(), existing_answers)
    }

    # Validate services exist
    try:
        errors = ServiceResolver.validate_services(
            selected_services, installed_services=installed_services
        )
        if errors:
            for error in errors:
                brand.error(f"{error}", err=True)
            raise typer.Exit(1)
    except typer.Exit:
        raise
    except Exception as e:
        brand.error(t("add_service.validation_failed", error=e), err=True)
        raise typer.Exit(1)

    # Check which services are already enabled
    already_enabled = []
    ai_upgrade: tuple[str, dict[str, Any]] | None = None
    # What each AI request changes, as it was checked and will be applied.
    ai_changes: dict[str, dict[str, Any]] = {}
    for service in selected_services:
        # Check if service is already enabled in answers (use base name for bracket syntax)
        base_service = service_base_map[service]
        # A bracket request against an installed service is an upgrade when
        # the project's answers fall short of it (auth basic -> org); the
        # spec's options decide, not a per-service table.
        try:
            delta = installed_delta(service, SERVICES[base_service], existing_answers)
            if base_service == AnswerKeys.SERVICE_AI and delta is not None:
                # What the project's own inference cannot serve is refused.
                ai_changes[service] = ai_delta(service, delta, existing_answers)
                ai_upgrade = (service, ai_changes[service])
        except VariantConflictError as exc:
            brand.error(str(exc), err=True)
            raise typer.Exit(1) from None
        if delta == {}:
            already_enabled.append(service)

    if already_enabled:
        typer.echo(
            t("add_service.already_enabled", services=", ".join(already_enabled))
        )

    # Filter out already enabled services
    services_to_add = [s for s in selected_services if s not in already_enabled]

    if not services_to_add:
        brand.success(t("add_service.all_enabled"))
        raise typer.Exit(0)

    # Handle AI service interactive configuration
    # We need to check if AI service is being added and prompt for configuration
    ai_config: dict[str, str | list[str] | bool] = {}
    for i, service in enumerate(services_to_add):
        base_service = service_base_map[service]
        if base_service == AnswerKeys.SERVICE_AI:
            if not service.startswith("ai["):
                # AI service without bracket syntax - prompt for configuration
                from ..cli.interactive import (
                    ask_rag_embedding,
                    interactive_ai_service_config,
                )

                backend, framework, providers, rag_enabled, voice_enabled = (
                    interactive_ai_service_config(base_service)
                )

                # Store config for later use
                ai_config["backend"] = backend
                ai_config["framework"] = framework
                ai_config["providers"] = providers
                ai_config["rag_enabled"] = rag_enabled
                ai_config["voice_enabled"] = voice_enabled

                # Build bracket syntax and update the service entry
                options = [backend, framework] + providers
                if rag_enabled:
                    options.append("rag")
                    embedder = rag_embedder(providers, existing_answers)
                    if embedder and not ask_rag_embedding(embedder):
                        options.append("embed_in_process")
                if voice_enabled:
                    options.append("voice")
                service_string = f"{base_service}[{','.join(options)}]"
                services_to_add[i] = service_string

                # Update the mapping with the new full service name
                service_base_map[service_string] = base_service
                # Remove old mapping entry
                del service_base_map[service]
            else:
                # AI service with bracket syntax - parse backend from options
                # Format: ai[backend,framework,provider1,provider2,...]
                from ..core.ai_service_parser import parse_ai_service_config

                config = parse_ai_service_config(service)
                ai_config["backend"] = config.backend
                ai_config["framework"] = config.framework
                ai_config["providers"] = config.providers

    # A new AI service is held to what an installed one's upgrade was
    # above (``ai_delta``), starting from what a removal leaves: not what
    # one removed before this left on.
    resets = SERVICES[AnswerKeys.SERVICE_AI].reset_answers_on_remove
    for asked in services_to_add:
        if service_base_map[asked] != AnswerKeys.SERVICE_AI or asked in ai_changes:
            continue
        named = variant_answers(asked, SERVICES[AnswerKeys.SERVICE_AI])
        providers = ai_config.get("providers")
        if isinstance(providers, list):
            named[AnswerKeys.AI_PROVIDERS] = ",".join(providers)
        try:
            checked = ai_delta(asked, named, {**existing_answers, **resets})
        except VariantConflictError as exc:
            brand.error(str(exc), err=True)
            raise typer.Exit(1) from None
        ai_changes[asked] = {**resets, **checked}

    # Resolve service dependencies to components
    try:
        required_components, _ = ServiceResolver.resolve_service_dependencies(
            services_to_add, installed_services=installed_services
        )
    except ValueError as e:
        brand.error(t("add_service.resolve_failed", error=e), err=True)
        raise typer.Exit(1)

    # An installed AI service brings inference for the providers the
    # project will have, which the request's brackets alone do not name.
    if ai_upgrade is not None:
        required_components = [
            c
            for c in required_components
            if extract_base_component_name(c) != ComponentNames.INFERENCE
        ] + upgrade_inference(*ai_upgrade, existing_answers)

    # If AI service selected SQLite backend, ensure database is in required components
    if ai_config.get("backend") == StorageBackends.SQLITE:
        required_components.append(ComponentNames.DATABASE)

    # One entry per component: ``database[sqlite]`` and ``database`` are the
    # same component, and the first (options and all) is the one added.
    by_name: dict[str, str] = {}
    for component in required_components:
        by_name.setdefault(extract_base_component_name(component), component)
    required_components = list(by_name.values())

    # Check which components are already enabled
    enabled_components = []
    missing_components = []

    for component in required_components:
        include_key = AnswerKeys.include_key(component)
        if existing_answers.get(include_key) is True or component in CORE_COMPONENTS:
            enabled_components.append(extract_base_component_name(component))
        else:
            missing_components.append(component)

    # Show what will be added
    brand.accent(f"\n{t('add_service.services_to_add')}", bold=True)
    experimental: list[str] = []
    for service in services_to_add:
        base_service = service_base_map[service]
        if base_service in SERVICES:
            desc = _translated_service_desc(
                base_service, SERVICES[base_service].description
            )
            typer.echo(f"   • {service}: {desc}")
            if SERVICES[base_service].experimental:
                experimental.append(service)
    warn_experimental(experimental)

    # Show component requirements
    if missing_components:
        brand.warn(f"\n{t('add_service.required_components')}")
        for component in missing_components:
            base = extract_base_component_name(component)
            if base in COMPONENTS:
                desc = _translated_component_desc(base, COMPONENTS[base].description)
                typer.echo(f"   • {component}: {desc}")

    if enabled_components:
        # Filter out core components from display
        non_core_enabled = [c for c in enabled_components if c not in CORE_COMPONENTS]
        if non_core_enabled:
            brand.success(
                f"\n{t('add_service.already_have_components', components=', '.join(non_core_enabled))}"
            )

    # Services whose schema this add migrates (AI on the memory backend has
    # none). Known before anything is written, so a database the running
    # stack holds is refused up front rather than after the files land.
    ai_backend = ai_config.get("backend", StorageBackends.MEMORY)
    if AnswerKeys.SERVICE_AI in installed_services:
        # An upgrade's brackets need not name the backend the project has.
        held = dict(existing_answers)
        for changes in ai_changes.values():
            held.update(changes)
        ai_backend = held.get(AnswerKeys.AI_BACKEND, StorageBackends.MEMORY)
    ai_needs_migrations = ai_backend != StorageBackends.MEMORY
    services_with_migrations = [
        s
        for s in services_to_add
        if service_base_map[s] in MIGRATION_SPECS
        and (service_base_map[s] != AnswerKeys.SERVICE_AI or ai_needs_migrations)
    ]
    if services_with_migrations:
        validate_database_is_free(target_path)

    # Confirm before proceeding
    typer.echo()
    if not yes and not typer.confirm(t("add_service.confirm"), default=True):
        brand.error(t("shared.operation_cancelled"))
        raise typer.Exit(0)

    # Add services using ManualUpdater. Everything from here writes, so a
    # failure anywhere resets to this point: files, the answers file and
    # conflict markers all go back, and the add can simply be run again.
    backup_tag = create_backup_point(target_path)
    succeeded = pending = False
    installed = project_deps.dependencies(target_path)
    try:
        updater = ManualUpdater(target_path)

        # Add missing components first
        for component in missing_components:
            brand.accent(f"\n{t('add_service.adding_component', component=component)}")

            # Prepare component-specific data
            component_data: dict[str, bool | str] = {}

            # Handle scheduler backend if needed
            if component == ComponentNames.SCHEDULER:
                scheduler_backend = detect_scheduler_backend([component])
                component_data[AnswerKeys.SCHEDULER_BACKEND] = scheduler_backend
            elif component == ComponentNames.DATABASE:
                component_data[AnswerKeys.DATABASE_ENGINE] = StorageBackends.SQLITE
            # A component a service pulls in (``ai[ollama]`` brings
            # inference) records its options' defaults, as ``aegis add`` does.
            component_data.update(component_option_answers(component))

            # Add the component, by its name: the bracket is its options,
            # already in component_data.
            result = updater.add_component(
                extract_base_component_name(component), component_data
            )

            if not result.success:
                brand.error(
                    t(
                        "add_service.failed_component",
                        component=component,
                        error=result.error_message,
                    ),
                    err=True,
                )
                raise typer.Exit(1)

            if result.files_modified:
                brand.success(
                    f"   {t('add_service.added_files', count=len(result.files_modified))}"
                )
            if result.files_skipped:
                brand.warn(
                    f"   {t('add_service.skipped_files', count=len(result.files_skipped))}"
                )
            if result.files_deleted:
                brand.accent(
                    f"   Cleaned {len(result.files_deleted)} empty stub file(s)"
                )
            if result.shared_files_need_manual_merge:
                brand.warn(
                    f"   {t('add_service.preserved_files', count=len(result.shared_files_need_manual_merge))}"
                )

        # Now add each service sequentially
        for service in services_to_add:
            brand.accent(f"\n{t('add_service.adding_service', service=service)}")

            # Prepare service-specific data
            service_data: dict[str, bool | str] = {}

            # Get base service name (strips variant syntax like [langchain,sqlite])
            base_service = service_base_map[service]

            # Answers the bracket request names (auth level today); the
            # updater derives whatever a level implies. Upgrades of an
            # installed service were filtered above through installed_delta.
            service_data.update(variant_answers(service, SERVICES[base_service]))

            service_installed = (
                existing_answers.get(AnswerKeys.include_key(base_service)) is True
            )

            # A fresh AI install takes the captured configuration; an
            # installed one keeps its own, changing only what the delta names.
            if base_service == AnswerKeys.SERVICE_AI and not service_installed:
                # Use providers from interactive config, or default to openai
                providers = ai_config.get("providers", [AIProviders.OPENAI])
                if isinstance(providers, list):
                    service_data[AnswerKeys.AI_PROVIDERS] = ",".join(providers)
                else:
                    service_data[AnswerKeys.AI_PROVIDERS] = str(providers)

                # Set backend and framework for pyproject.toml regeneration
                # This ensures alembic is included when sqlite backend is selected
                backend = ai_config.get("backend", StorageBackends.MEMORY)
                framework = ai_config.get("framework", "pydantic-ai")
                # Ensure backend and framework are strings (not lists from ai_config)
                if isinstance(backend, str):
                    service_data[AnswerKeys.AI_BACKEND] = backend
                if isinstance(framework, str):
                    service_data[AnswerKeys.AI_FRAMEWORK] = framework

            # An upgrade of an installed service applies what the project
            # still lacks: for a multi option that is the union with what it
            # has (``ai[openai]`` on an ollama project keeps ollama), for a
            # flag it is simply on.
            if base_service != AnswerKeys.SERVICE_AI:
                service_data.update(
                    installed_delta(service, SERVICES[base_service], existing_answers)
                    or {}
                )
            else:
                service_data.update(ai_changes[service])

            # For insights service, pass source flags
            if base_service == AnswerKeys.SERVICE_INSIGHTS:
                from ..core.insights_service_parser import (
                    DEFAULT_SOURCES,
                    is_insights_service_with_options,
                    parse_insights_service_config,
                )

                if is_insights_service_with_options(service):
                    insights_config = parse_insights_service_config(service)
                    sources = insights_config.sources
                else:
                    sources = DEFAULT_SOURCES
                service_data[AnswerKeys.INSIGHTS_GITHUB] = "github" in sources
                service_data[AnswerKeys.INSIGHTS_PYPI] = "pypi" in sources
                service_data[AnswerKeys.INSIGHTS_PLAUSIBLE] = "plausible" in sources
                service_data[AnswerKeys.INSIGHTS_REDDIT] = "reddit" in sources
            elif base_service == AnswerKeys.SERVICE_FINANCE:
                service_data.update(finance_answers(service))

            # Add the service (services are added like components)
            # Use base_service for file lookup, not the full variant name
            result = updater.add_component(base_service, service_data)

            if not result.success:
                brand.error(
                    t(
                        "add_service.failed_service",
                        service=service,
                        error=result.error_message,
                    ),
                    err=True,
                )
                raise typer.Exit(1)

            # Show results
            if result.files_modified:
                brand.success(
                    f"   {t('add_service.added_files', count=len(result.files_modified))}"
                )
            if result.files_skipped:
                brand.warn(
                    f"   {t('add_service.skipped_files', count=len(result.files_skipped))}"
                )
            if result.files_deleted:
                brand.accent(
                    f"   Cleaned {len(result.files_deleted)} empty stub file(s)"
                )
            if result.shared_files_need_manual_merge:
                brand.warn(
                    f"   {t('add_service.preserved_files', count=len(result.shared_files_need_manual_merge))}"
                )

        # A conflict left in a shared file stops here, as ``update`` does:
        # writing the schema imports the app, and a marker breaks that
        # import. The files and the markers stay for the user to resolve;
        # ``--finish`` writes the schema after.
        base_services = [service_base_map[s] for s in services_to_add]
        if held := updater.write_schema_or_hold(
            base_services, backup_tag=backup_tag, installed=installed
        ):
            brand.warn("\n" + held)
            succeeded = pending = True
            return

        brand.success(f"\n{t('add_service.success')}")

        # Show project map with newly added services + auto-added components highlighted
        # Normalize missing_components to base names so highlight and uses are consistent
        normalized_missing = {
            extract_base_component_name(c) for c in missing_components
        }
        all_newly_added = base_services + list(normalized_missing)

        # Build uses dict for existing dependencies (components that already existed)
        uses: dict[str, list[str]] = {}
        for service in services_to_add:
            base_service = service_base_map[service]
            service_deps = get_service_dependencies(base_service)
            for dep in service_deps:
                # Only show uses for components that already existed (not newly added)
                if dep not in normalized_missing and dep not in CORE_COMPONENTS:
                    uses.setdefault(dep, []).append(base_service)

        typer.echo()
        render_project_map(target_path, highlight=all_newly_added, uses=uses)

        # Provide next steps
        if len(services_to_add) > 0 or len(missing_components) > 0:
            Messages.print_review_changes()

        Messages.print_next_steps(
            rebuild=project_deps.dependencies(target_path) != installed
        )

        # Service-specific guidance (use base service names for comparison)
        if AnswerKeys.SERVICE_AUTH in base_services:
            project_slug = existing_answers.get(AnswerKeys.PROJECT_SLUG, "my-project")
            brand.accent(f"\n{t('add_service.auth_setup')}", bold=True)
            cmd = typer.style(f"{project_slug} auth create-test-users", bold=True)
            typer.echo(t("add_service.auth_create_users", cmd=cmd))
            url = typer.style(local_url(target_path, "/docs"), bold=True)
            typer.echo(t("add_service.auth_view_routes", url=url))

        if AnswerKeys.SERVICE_AI in base_services:
            project_slug = existing_answers.get(AnswerKeys.PROJECT_SLUG, "my-project")
            raw_providers = ai_config.get("providers")
            chosen_providers = (
                [str(p).lower() for p in raw_providers if p]
                if isinstance(raw_providers, list)
                else []
            )
            _print_ai_setup(project_slug, chosen_providers)

        succeeded = True
    except typer.Exit:
        raise
    except Exception as e:
        brand.error(f"\n{t('add_service.failed', error=e)}", err=True)
        raise typer.Exit(1) from None
    finally:
        if backup_tag and not succeeded:
            _, message = rollback_to_backup(target_path, backup_tag)
            typer.echo(f"   {t('add_service.rolled_back', detail=message)}", err=True)
        if backup_tag and not pending:
            cleanup_backup_tag(target_path, backup_tag)
