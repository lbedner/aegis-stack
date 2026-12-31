"""
Add command implementation.

Adds components to an existing Aegis Stack project using Copier's update mechanism.
"""

from pathlib import Path
from typing import Any

import typer

from ..cli import brand
from ..cli.utils import detect_scheduler_backend
from ..cli.validation import (
    parse_comma_separated_list,
    validate_copier_project,
    validate_database_is_free,
    validate_git_repository,
)
from ..constants import (
    AnswerKeys,
    ComponentNames,
    Messages,
    PostgresProviders,
    StorageBackends,
    WorkerBackends,
)
from ..core import project_deps
from ..core.component_utils import (
    extract_base_component_name,
    extract_base_service_name,
    extract_engine_info,
    split_bracket_list,
)
from ..core.components import COMPONENTS, CORE_COMPONENTS
from ..core.copier_manager import load_copier_answers
from ..core.dependency_resolver import DependencyResolver
from ..core.manual_updater import ManualUpdater
from ..core.migration_generator import get_services_needing_migrations
from ..core.option_spec import (
    VariantConflictError,
    installed_delta,
    is_spec_with_options,
    multi_values,
    parse_options,
)
from ..core.plugins.discovery import discover_plugins
from ..core.plugins.naming import dist_name
from ..core.plugins.spec import PluginSpec
from ..core.project_map import render_project_map
from ..core.selection import typed
from ..core.services import SERVICES
from ..core.stack_rules import component_option_answers, idle_inference_rule
from ..core.version_compatibility import validate_version_compatibility
from ..i18n import lazy_t, t


def _resolve_plugin(spec_str: str) -> tuple[PluginSpec, str] | None:
    """Match ``spec_str`` (with or without bracket options) against a
    discovered external plugin.

    Returns ``(spec, module_name)`` where ``module_name`` is the
    importable Python package (e.g. ``"aegis_stack_scraper"``) — the
    spec's ``name`` is a logical identifier and may differ. The module
    name is what the template resolver and the runtime importer need.
    Returns ``None`` if no plugin matches.

    Module-name resolution iterates entry points and re-loads each
    spec until the names match. ``ep.name`` and ``spec.name`` are
    free to differ, so matching on entry-point name alone misses
    cases where a plugin author exposes ``my_pkg = ...`` but the
    spec says ``name="scraper"``.
    """
    from importlib.metadata import entry_points

    base_name = extract_base_service_name(spec_str)
    for plugin in discover_plugins():
        if plugin.name != base_name:
            continue
        for ep in entry_points(group="aegis.plugins"):
            # Mirror ``_load_plugin_spec`` in ``plugins.discovery``: the
            # entry point can resolve to either a factory callable
            # (``"pkg:get_spec"``) or a pre-built ``PluginSpec`` instance
            # (``"pkg:SPEC"``). Calling unconditionally would crash on
            # the instance shape and fall through to the plugin.name
            # fallback below — which usually picks the wrong module
            # name when the package directory differs from the spec
            # name (e.g. ``aegis_stack_scraper`` vs ``scraper``).
            try:
                loader = ep.load()
                ep_spec = loader() if callable(loader) else loader
            except Exception:
                continue
            if getattr(ep_spec, "name", None) == plugin.name:
                # ``ep.value`` is "module.path:attr" — the module path
                # is everything before the colon, top-level package is
                # everything before the first dot.
                module_name = ep.value.split(":")[0].split(".")[0]
                return (plugin, module_name)
        # Fallback: no entry point matched (shouldn't happen — discovery
        # populated this spec from one). Use plugin.name as module name;
        # if it's wrong, template resolution will surface a clear
        # ``ModuleNotFoundError``.
        return (plugin, plugin.name)
    return None


def _install_plugin(
    spec_str: str,
    target_path: Path,
    yes: bool,
    force: bool = False,
    *,
    run_post_gen: bool = True,
) -> None:
    """Run the full ``aegis add <plugin>`` flow for an external plugin.

    Mirrors the component flow's structure (validate, confirm, render,
    summarize) but the rendering goes through ``ManualUpdater.add_plugin``,
    which appends a ``_plugins`` entry, regenerates shared files, and
    drops the plugin's own template tree.

    The ``force`` flag bypasses the aegis-version compatibility check
    (#777). The user already confirmed they understand the risk;
    we let the install proceed.

    The ``run_post_gen`` keyword controls the trailing ``uv sync`` /
    ``make fix`` pass. The top-level CLI invocation keeps the default
    ``True``; recursive calls (a plugin dep that's itself a plugin)
    pass ``False`` so the outermost call runs sync exactly once for
    the entire dependency tree. Without this, a target plugin with
    N transitive deps would do N+1 sync passes.
    """
    from ..core.plugins.compat import check_aegis_version_compat

    resolved = _resolve_plugin(spec_str)
    if resolved is None:
        # Caller should have checked first; defensive guard.
        brand.error(
            f"Plugin not found: {extract_base_component_name(spec_str)!r}", err=True
        )
        raise typer.Exit(1)

    plugin_spec, plugin_module_name = resolved

    # Aegis-version compat (#777). Plugins built for a different CLI
    # major may rely on internals that moved or were renamed; we'd
    # rather refuse the install than ship a broken project. ``--force``
    # bypasses for users who know what they're doing.
    compatible, error_msg = check_aegis_version_compat(plugin_spec)
    if not compatible:
        if force:
            brand.warn(f"Forcing install despite version mismatch: {error_msg}")
        else:
            brand.error(error_msg, err=True)
            typer.echo(
                "   Pass --force to install anyway (incompatible plugins "
                "may render broken templates).",
                err=True,
            )
            raise typer.Exit(1)

    # Parse bracket-syntax options, e.g. ``scraper[playwright]``.
    parsed_options: dict | None = None
    if is_spec_with_options(spec_str):
        try:
            parsed_options = parse_options(spec_str, plugin_spec)
        except ValueError as e:
            brand.error(f"Invalid options: {e}", err=True)
            raise typer.Exit(1) from e

    # Forward dependency resolution (#776). Walks the plugin's
    # ``required_components`` / ``required_services`` / ``required_plugins``
    # transitively and queues anything missing from the project.
    # Components and services are auto-installed in topological order
    # before the target plugin. Missing pip packages (plugin deps that
    # aren't installed) abort with a clear ``pip install`` instruction
    # — auto-fetching from PyPI would be a network side effect from
    # what's nominally a configure command.
    from ..core.copier_manager import load_copier_answers
    from ..core.plugins.resolver import (
        CircularDependencyError,
        PluginKind,
        UnknownDependencyError,
        format_plan,
        resolve_dependencies,
    )

    try:
        existing_answers = load_copier_answers(target_path)
    except FileNotFoundError as e:
        brand.error(str(e), err=True)
        raise typer.Exit(1) from e

    try:
        # ``parsed_options`` goes in so the options' ``auto_requires`` is
        # part of the plan: an option that names a component it needs has
        # to install it, not merely render as though it were there.
        plan = resolve_dependencies(
            plugin_spec, existing_answers, parsed_options=parsed_options
        )
    except CircularDependencyError as e:
        brand.error(f"Circular plugin dependency: {e}", err=True)
        raise typer.Exit(1) from e
    except UnknownDependencyError as e:
        brand.error(str(e), err=True)
        raise typer.Exit(1) from e
    except ValueError as e:
        # A variant the project cannot satisfy without a deliberate change
        # (``ai[langchain]`` on a pydantic-ai project), or a bracket value
        # the spec does not know.
        brand.error(str(e), err=True)
        raise typer.Exit(1) from e

    if plan.unresolved_plugins:
        brand.error(
            f"\n{plugin_spec.name!r} requires plugin packages that aren't installed:",
            err=True,
        )
        for missing in plan.unresolved_plugins:
            typer.echo(f"   pip install {dist_name(missing)}", err=True)
        typer.echo(
            "\n   Install them and re-run ``aegis add``.",
            err=True,
        )
        raise typer.Exit(1)

    if any(
        spec.migrations for spec in (plugin_spec, *(d.spec for d in plan.to_install))
    ):
        validate_database_is_free(target_path)

    # Single confirmation gate. Show the dep plan (if any) + the target
    # plugin's identity, then ask once. Declining leaves the project
    # untouched; accepting commits to installing deps + target as one
    # atomic action. Earlier versions split this into two prompts and
    # installed deps between them — declining the second prompt left
    # the project in a partial state.
    if plan.to_install:
        typer.echo("\n" + format_plan(plan, plugin_spec.name))

    typer.echo(f"\n{t('add.plugin_installing', name=plugin_spec.name)}")
    typer.echo(f"   Description: {plugin_spec.description}")
    typer.echo(f"   Version: {plugin_spec.version}")
    typer.echo(f"   Verified: {plugin_spec.verified}")
    if parsed_options:
        typer.echo(f"   Options: {parsed_options}")

    if not yes and not typer.confirm(
        t("add.plugin_confirm", name=plugin_spec.name), default=True
    ):
        brand.error(t("shared.operation_cancelled"))
        raise typer.Exit(0)

    # Apply the plan in topological order. In-tree components share
    # ``ManualUpdater.add_component``; in-tree services use
    # ``add_service`` so their migrations get bootstrapped and run
    # (just routing through ``add_component`` would land the answer
    # flag but leave the service's tables uncreated). Plugin deps
    # recurse into ``_install_plugin`` so their own deps are resolved
    # and their own ``add_plugin`` lifecycle runs. Every dep install
    # passes ``run_post_gen=False`` — we batch the ``uv sync`` /
    # ``make fix`` pass to a single invocation at the very end so
    # adding a plugin with N transitive deps doesn't trigger N+1
    # syncs. Recursive calls pass ``yes=True`` because the user
    # already confirmed the full plan.
    installed = project_deps.dependencies(target_path)
    for dep in plan.to_install:
        typer.echo(f"\n→ Installing dependency: {dep.variant or dep.name}")
        # A variant dep (``auth[org]``) carries the answers it changes;
        # ``add_service`` treats a delta on an installed service as an
        # upgrade. Bare deps pass None and get the defaults.
        data = dep.answers_delta or None
        if dep.kind == PluginKind.COMPONENT:
            dep_updater = ManualUpdater(target_path)
            dep_result = dep_updater.add_component(dep.name, data, run_post_gen=False)
        elif dep.name in SERVICES:
            dep_updater = ManualUpdater(target_path)
            dep_result = dep_updater.add_service(dep.name, data, run_post_gen=False)
        else:
            _install_plugin(
                dep.name, target_path, yes=True, force=force, run_post_gen=False
            )
            continue

        if not dep_result.success:
            brand.error(
                f"Dependency {dep.name!r} failed to install: "
                f"{dep_result.error_message}",
                err=True,
            )
            raise typer.Exit(1)
        if dep_result.warn_held():
            raise typer.Exit(1)

    updater = ManualUpdater(target_path)
    result = updater.add_plugin(
        spec=plugin_spec,
        plugin_module_name=plugin_module_name,
        plugin_options=parsed_options,
        run_post_gen=False,
    )

    if not result.success:
        brand.error(f"\nPlugin install failed: {result.error_message}", err=True)
        raise typer.Exit(1)
    if result.warn_held():
        if not run_post_gen:  # What it is a dependency of cannot go on.
            raise typer.Exit(1)
        return

    # One sync + format pass for the entire dependency tree. Recursive
    # ``_install_plugin`` invocations forwarded ``run_post_gen=False``;
    # the outermost (top-level CLI) call hits this branch with
    # ``run_post_gen=True`` and amortises the post-gen cost across all
    # the deps + the target plugin.
    if run_post_gen:
        updater.run_post_generation_tasks()

    brand.success(f"\n{t('add.plugin_success', name=plugin_spec.name)}")
    typer.echo()
    render_project_map(target_path, highlight=[plugin_spec.name])
    Messages.print_next_steps(
        rebuild=project_deps.dependencies(target_path) != installed
    )


def _translated_desc(name: str, fallback: str) -> str:
    """Get translated description for a component, with fallback."""
    key = f"component.{name}"
    result = t(key)
    return result if result != key else fallback


def add_command(
    components: str | None = typer.Argument(
        None,
        help=lazy_t("add.help_arg_components"),
    ),
    interactive: bool = typer.Option(
        False,
        "--interactive",
        "-i",
        help=lazy_t("common.help_interactive_components"),
    ),
    backend: str | None = typer.Option(
        None,
        "--backend",
        "-b",
        help=lazy_t("add.help_opt_scheduler_backend"),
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
) -> None:
    """
    Add components to an existing Aegis Stack project.

    This command uses Copier's update mechanism to add new components
    to a project that was generated with 'aegis init'.

    Examples:

        - aegis add scheduler

        - aegis add worker,database

        - aegis add scheduler --project-path ../my-project

        - aegis --verbose add worker (show detailed file operations)

    Note: This command only works with projects generated using Copier
    (the default since v0.2.0).

    Global options: Use --verbose/-v before the command for detailed output.
    """

    typer.echo(t("add.title"))
    typer.echo("=" * 50)

    # Resolve project path
    target_path = Path(project_path).resolve()

    # Validate it's a Copier project
    validate_copier_project(target_path, "add")

    typer.echo(t("add.project", path=target_path))

    # Check version compatibility between CLI and project template
    validate_version_compatibility(target_path, command_name="add", force=force)

    # Validate components argument or interactive mode
    if not interactive and not components:
        brand.error(t("add.error_no_args"), err=True)
        typer.echo(f"   {t('add.usage_hint')}", err=True)
        typer.echo(f"   {t('add.interactive_hint')}", err=True)
        raise typer.Exit(1)

    # Plugin / service dispatch — single-name args only. Plugins use
    # bracket syntax which doesn't compose with comma-separated lists;
    # services route through the existing add-service implementation
    # (Phase 2 of #771: unify the entry point, defer the
    # implementation-merge).
    if components and len(split_bracket_list(components)) == 1:
        if _resolve_plugin(components) is not None:
            validate_git_repository(target_path)
            _install_plugin(components, target_path, yes, force=force)
            return

        # The tolerant helper: service options (``ai[langchain,openai]``)
        # hold commas that ``extract_base_component_name`` rejects.
        service_base = extract_base_service_name(components)
        if service_base in SERVICES:
            from .add_service import add_service_command

            add_service_command(
                services=components,
                interactive=False,
                project_path=str(target_path),
                yes=yes,
                finish=False,
            )
            return

    # Interactive mode
    if interactive:
        if components:
            brand.warn(t("shared.interactive_ignores_args"))

        from ..cli.interactive import interactive_component_add_selection

        selected_components, scheduler_backend = interactive_component_add_selection(
            target_path
        )

        if not selected_components:
            brand.success(f"\n{t('shared.no_components_selected')}")
            raise typer.Exit(0)

        # Convert to comma-separated string for existing logic
        components = ",".join(selected_components)

        # Auto-confirm in interactive mode
        yes = True

    # Verify project is in a git repository (required for Copier updates)
    validate_git_repository(target_path)

    # Parse and validate components
    assert components is not None  # Already validated by check above
    selected_components = parse_comma_separated_list(components, "component")
    components_raw = selected_components  # Keep for bracket syntax parsing

    # Parse bracket syntax for the scheduler backend (e.g. "scheduler[sqlite]"),
    # database engine/provider (e.g. "database[postgres]", "database[neon]"),
    # and the worker backend (e.g. "worker[dramatiq]"). Bracket syntax takes
    # precedence over the --backend flag.
    worker_backend: str | None = None
    database_engine: str | None = None
    postgres_provider: str | None = None
    for comp in components_raw:
        try:
            base_name = extract_base_component_name(comp)
            if base_name == ComponentNames.SCHEDULER:
                engine = extract_engine_info(comp)
                if engine:
                    if backend and backend != engine:
                        brand.warn(
                            t("add.bracket_override", engine=engine, backend=backend)
                        )
                    backend = engine
            elif base_name == ComponentNames.DATABASE:
                engine = extract_engine_info(comp)
                if engine == PostgresProviders.NEON:
                    database_engine = StorageBackends.POSTGRES
                    postgres_provider = PostgresProviders.NEON
                elif engine:
                    database_engine = engine
            elif base_name == ComponentNames.WORKER:
                engine = extract_engine_info(comp)
                if engine:
                    worker_backend = engine
        except ValueError as e:
            brand.error(t("add.invalid_format", error=e), err=True)
            raise typer.Exit(1)

    # Extract base component names for validation (removes bracket syntax)
    base_components = []
    for comp in selected_components:
        try:
            base_name = extract_base_component_name(comp)
            base_components.append(base_name)
        except ValueError as e:
            brand.error(t("add.invalid_format", error=e), err=True)
            raise typer.Exit(1)

    # Validate components exist and resolve dependencies
    try:
        # Validate component names and resolve dependencies
        errors = DependencyResolver.validate_components(base_components)
        if errors:
            for error in errors:
                brand.error(f"{error}", err=True)
            raise typer.Exit(1)

        # Resolve dependencies
        resolved_components = DependencyResolver.resolve_dependencies(base_components)

        # Show dependency resolution
        auto_added = DependencyResolver.get_missing_dependencies(base_components)
        if auto_added:
            typer.echo(t("add.auto_added_deps", deps=", ".join(auto_added)))

    except typer.Exit:
        raise
    except Exception as e:
        brand.error(t("add.validation_failed", error=e), err=True)
        raise typer.Exit(1)

    # Load existing project configuration
    try:
        existing_answers = load_copier_answers(target_path)
    except Exception as e:
        brand.error(t("add.load_config_failed", error=e), err=True)
        raise typer.Exit(1)

    # A component that declares options (``inference[docker]``) records each
    # option's answer; a bare name records the defaults (the engine: the
    # project's local AI provider's).
    providers = multi_values(existing_answers.get(AnswerKeys.AI_PROVIDERS))
    option_answers: dict[str, dict[str, str]] = {}
    requested: dict[str, str] = {}
    for comp in components_raw:
        base = extract_base_component_name(comp)
        requested[base] = comp
        try:
            # The scheduler's and the worker's brackets are checked where
            # their backends are.
            if base not in (ComponentNames.SCHEDULER, ComponentNames.WORKER):
                parse_options(comp, typed(COMPONENTS[base]))
            option_answers[base] = component_option_answers(comp, providers)
        except ValueError as e:
            brand.error(t("add.invalid_format", error=e), err=True)
            raise typer.Exit(1) from e

    # Check which components are already enabled. A bracket request on one
    # that changes an answer (``inference[llamacpp]`` on an Ollama project)
    # is a variant change instead, applying only what the brackets name.
    already_enabled = []
    for component in resolved_components:
        named = requested.get(component, component)
        try:
            delta = installed_delta(named, COMPONENTS[component], existing_answers)
        except VariantConflictError as e:
            brand.error(str(e), err=True)
            raise typer.Exit(1) from None
        if delta:
            option_answers[component] = delta
        elif delta is not None:
            already_enabled.append(component)

    if already_enabled:
        typer.echo(t("add.already_enabled", components=", ".join(already_enabled)))

    # The inference component as it would stand: a variant change's delta
    # over the project's answers, or a new one's full answers.
    inference = option_answers.get(ComponentNames.INFERENCE)
    if (
        inference is not None
        and ComponentNames.INFERENCE not in already_enabled
        and (rule := idle_inference_rule({**existing_answers, **inference}))
    ):
        brand.error(rule, err=True)
        raise typer.Exit(1)

    # Filter out already enabled and core components
    components_to_add = [
        c
        for c in resolved_components
        if c not in already_enabled and c not in CORE_COMPONENTS
    ]

    if not components_to_add:
        brand.success(t("add.all_enabled"))
        raise typer.Exit(0)

    # Detect scheduler backend if adding scheduler
    scheduler_backend = StorageBackends.MEMORY
    if ComponentNames.SCHEDULER in components_to_add:
        # Use explicit backend flag/bracket syntax if provided, otherwise detect
        # from the raw bracketed component specs so "scheduler,database[postgres]"
        # picks up the requested database engine.
        scheduler_backend = backend or detect_scheduler_backend(components_raw)

        # Validate backend (memory, sqlite, postgres)
        valid_backends = [
            StorageBackends.MEMORY,
            StorageBackends.SQLITE,
            StorageBackends.POSTGRES,
        ]
        if scheduler_backend not in valid_backends:
            brand.error(
                t("add.invalid_scheduler_backend", backend=scheduler_backend), err=True
            )
            typer.echo(
                f"   {t('add.valid_backends', options=', '.join(valid_backends))}",
                err=True,
            )
            raise typer.Exit(1)

        # A persistent scheduler must match the database engine — either the
        # project's existing database or an explicitly requested database[...]
        # in the same command.
        existing_db_engine = existing_answers.get(AnswerKeys.DATABASE_ENGINE)
        db_already_enabled = (
            existing_answers.get(AnswerKeys.include_key(ComponentNames.DATABASE))
            is True
        )
        if (
            scheduler_backend in (StorageBackends.SQLITE, StorageBackends.POSTGRES)
            and database_engine
            and database_engine != scheduler_backend
        ):
            brand.error(
                t(
                    "add.scheduler_db_engine_mismatch",
                    backend=scheduler_backend,
                    engine=database_engine,
                ),
                err=True,
            )
            raise typer.Exit(1)
        if (
            scheduler_backend in (StorageBackends.SQLITE, StorageBackends.POSTGRES)
            and db_already_enabled
            and existing_db_engine
            and existing_db_engine != scheduler_backend
        ):
            brand.error(
                t(
                    "add.scheduler_db_engine_mismatch",
                    backend=scheduler_backend,
                    engine=existing_db_engine,
                ),
                err=True,
            )
            raise typer.Exit(1)

        # Persistent backends need a database component; auto-add one (with a
        # matching engine) if the project doesn't have it yet.
        if (
            scheduler_backend in (StorageBackends.SQLITE, StorageBackends.POSTGRES)
            and not db_already_enabled
            and ComponentNames.DATABASE not in components_to_add
        ):
            components_to_add.append(ComponentNames.DATABASE)
            typer.echo(t("add.auto_added_db"))

    # Show what will be added
    typer.echo(f"\n{t('add.components_to_add')}")
    for component in components_to_add:
        if component in COMPONENTS:
            desc = _translated_desc(component, COMPONENTS[component].description)
            typer.echo(f"   • {component}: {desc}")

    if (
        ComponentNames.SCHEDULER in components_to_add
        and scheduler_backend != StorageBackends.MEMORY
    ):
        typer.echo(f"\n{t('add.scheduler_backend', backend=scheduler_backend)}")

    # Prepare update data for Copier
    update_data: dict[str, bool | str] = {}

    for component in components_to_add:
        include_key = AnswerKeys.include_key(component)
        update_data[include_key] = True
        update_data.update(
            option_answers.get(component) or component_option_answers(component)
        )

    # Add scheduler backend configuration if adding scheduler
    if ComponentNames.SCHEDULER in components_to_add:
        update_data[AnswerKeys.SCHEDULER_BACKEND] = scheduler_backend

    # Add database engine configuration if adding database. Prefer an explicit
    # database[...] bracket option; otherwise match the scheduler backend when
    # adding the DB for a persistent scheduler, or default to SQLite.
    if ComponentNames.DATABASE in components_to_add:
        update_data[AnswerKeys.DATABASE_ENGINE] = (
            database_engine
            or (
                StorageBackends.POSTGRES
                if scheduler_backend == StorageBackends.POSTGRES
                else StorageBackends.SQLITE
            )
        )
        if postgres_provider:
            update_data[AnswerKeys.POSTGRES_PROVIDER] = postgres_provider

    # Add worker backend configuration when adding worker with a bracket backend
    # (e.g. "worker[dramatiq]"); without this the add path falls back to the
    # copier default (arq) and silently ignores the chosen backend.
    if ComponentNames.WORKER in components_to_add and worker_backend:
        if worker_backend not in WorkerBackends.ALL:
            brand.error(
                t("add.invalid_worker_backend", backend=worker_backend), err=True
            )
            raise typer.Exit(1)
        update_data[AnswerKeys.WORKER_BACKEND] = worker_backend

    def tables_new_in(answers: dict[str, Any]) -> bool:
        """Whether ``answers`` have a spec with tables that the project,
        as it was, does not: init's rule."""
        return bool(
            set(get_services_needing_migrations(answers))
            - set(get_services_needing_migrations(existing_answers))
        )

    if tables_new_in({**existing_answers, **update_data}):
        validate_database_is_free(target_path)

    # Confirm before proceeding
    typer.echo()
    if not yes and not typer.confirm(t("add.confirm"), default=True):
        brand.error(t("shared.operation_cancelled"))
        raise typer.Exit(0)

    # Add components using ManualUpdater
    # This is the standard approach for adding components at the same template version
    # (Copier's run_update is designed for template VERSION upgrades, not component additions)
    installed = project_deps.dependencies(target_path)
    try:
        updater = ManualUpdater(target_path)

        # Add each component sequentially
        for component in components_to_add:
            typer.echo(f"\n{t('add.adding', component=component)}")

            # Prepare component-specific data
            component_data: dict[str, bool | str] = {}
            if (
                component == ComponentNames.SCHEDULER
                and AnswerKeys.SCHEDULER_BACKEND in update_data
            ):
                component_data[AnswerKeys.SCHEDULER_BACKEND] = update_data[
                    AnswerKeys.SCHEDULER_BACKEND
                ]
                # The scheduler's own models gate their Postgres schema on the
                # engine, and the database component is added after this one,
                # so without this they render unqualified on a project that
                # ends up Postgres.
                if AnswerKeys.DATABASE_ENGINE in update_data:
                    component_data[AnswerKeys.DATABASE_ENGINE] = update_data[
                        AnswerKeys.DATABASE_ENGINE
                    ]
            elif (
                component == ComponentNames.DATABASE
                and AnswerKeys.DATABASE_ENGINE in update_data
            ):
                component_data[AnswerKeys.DATABASE_ENGINE] = update_data[
                    AnswerKeys.DATABASE_ENGINE
                ]
                if AnswerKeys.POSTGRES_PROVIDER in update_data:
                    component_data[AnswerKeys.POSTGRES_PROVIDER] = update_data[
                        AnswerKeys.POSTGRES_PROVIDER
                    ]
            elif (
                component == ComponentNames.WORKER
                and AnswerKeys.WORKER_BACKEND in update_data
            ):
                component_data[AnswerKeys.WORKER_BACKEND] = update_data[
                    AnswerKeys.WORKER_BACKEND
                ]

            component_data.update(
                option_answers.get(component) or component_option_answers(component)
            )

            # Add the component
            result = updater.add_component(component, component_data)

            if not result.success:
                brand.error(
                    t(
                        "add.failed_component",
                        component=component,
                        error=result.error_message,
                    ),
                    err=True,
                )
                raise typer.Exit(1)

            # Show results
            if result.files_modified:
                brand.success(
                    f"   {t('add.added_files', count=len(result.files_modified))}"
                )
            if result.files_skipped:
                brand.warn(
                    f"   {t('add.skipped_files', count=len(result.files_skipped))}"
                )
            # A component's answer only reaches a file when that file is
            # rendered. Plugin trees were re-rendered just now; in-tree
            # specs keep their branch until an update, and silence there
            # is what left projects contradicting their own answers.
            if result.plugins_rerendered:
                brand.success(
                    f"   {t('add.plugins_rerendered', names=', '.join(result.plugins_rerendered))}"
                )
            if result.specs_needing_update:
                typer.echo("")
                brand.warn(
                    t(
                        "add.specs_need_update",
                        names=", ".join(result.specs_needing_update),
                    )
                )
                typer.echo(f"   {t('add.specs_need_update_hint')}")

        # Revisions for whatever this add brought that owns tables (a
        # persistent scheduler, secrets, mcp's activity record once a
        # database lands), then applied. A
        # spec keeping no tables on the backend chosen (a memory scheduler)
        # brings none, and no empty alembic/ to fail the project's own
        # revision check (aegis-stack#1424).
        # A conflict left in a shared file holds them for ``--finish``, as
        # ``add-service`` does: writing them imports the app (#2202).
        if tables_new_in(load_copier_answers(target_path)) and (
            held := updater.write_schema_or_hold([], installed=installed)
        ):
            brand.warn("\n" + held)
            return

        brand.success(f"\n{t('add.success')}")

        # Show project map with newly added components highlighted
        typer.echo()
        render_project_map(target_path, highlight=components_to_add)

        # Note: Shared file updates are already shown during the update process
        # Just provide next steps

        if len(components_to_add) > 0:
            Messages.print_review_changes()

        Messages.print_next_steps(
            rebuild=project_deps.dependencies(target_path) != installed
        )

    except typer.Exit:
        raise
    except Exception as e:
        brand.error(f"\n{t('add.failed', error=e)}", err=True)
        raise typer.Exit(1)
