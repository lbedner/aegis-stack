"""
Remove command implementation.

Removes components from an existing Aegis Stack project using manual file deletion.
"""

from pathlib import Path
from typing import Any

import typer

from ..cli import brand
from ..cli.validation import (
    parse_comma_separated_list,
    validate_copier_project,
    validate_database_is_free,
)
from ..constants import AnswerKeys, ComponentNames, Messages, StorageBackends
from ..core.component_utils import (
    extract_base_component_name,
    extract_base_service_name,
    split_bracket_list,
)
from ..core.components import COMPONENTS, CORE_COMPONENTS
from ..core.copier_manager import load_copier_answers
from ..core.dependency_resolver import DependencyResolver
from ..core.manual_updater import ManualUpdater
from ..core.migration_generator import MIGRATION_SPECS
from ..core.option_spec import answer_on, compute_auto_requires, options_in
from ..core.plugins.compat import installed, reverse_dependents
from ..core.plugins.discovery import discover_plugins
from ..core.selection import typed
from ..core.services import SERVICES
from ..core.stack_rules import stranded
from ..core.version_compatibility import validate_version_compatibility
from ..i18n import lazy_t, t
from .add import _resolve_plugin


def _uninstall_plugin(
    name: str,
    target_path: Path,
    yes: bool,
    force: bool,
) -> None:
    """Run the full ``aegis remove <plugin>`` flow for an external plugin.

    Mirrors the component remove flow's structure but routes through
    ``ManualUpdater.remove_plugin``.
    """
    # The module name locates the plugin's template tree, so remove can
    # take out everything add rendered, not only what the manifest lists.
    resolved = _resolve_plugin(name)
    if resolved is None:
        brand.error(f"Plugin not found: {name!r}", err=True)
        raise typer.Exit(1)
    plugin_spec, plugin_module_name = resolved

    answers = load_copier_answers(target_path)
    candidates = dependency_candidates()
    refuse_dependents([plugin_spec.name], answers, force, candidates)
    unused = unused_after([plugin_spec.name], answers, candidates)

    if plugin_spec.migrations:
        validate_database_is_free(target_path)

    typer.echo(f"\n{t('remove.plugin_removing', name=plugin_spec.name)}")
    if not yes and not typer.confirm(
        t("remove.plugin_confirm", name=plugin_spec.name), default=False
    ):
        brand.error(t("shared.operation_cancelled"))
        raise typer.Exit(0)

    updater = ManualUpdater(target_path)
    result = updater.remove_plugin(plugin_spec, plugin_module_name)

    if not result.success:
        brand.error(f"\nPlugin remove failed: {result.error_message}", err=True)
        raise typer.Exit(1)
    if result.warn_held():
        return

    brand.success(f"\n{t('remove.plugin_success', name=plugin_spec.name)}")
    say_unused(unused)
    if plugin_spec.migrations:
        typer.echo(
            "   Its tables were exported to <STORAGE_ROOT>/plugin-exports/ and "
            "dropped; adding the plugin again restores them. A deployed "
            "database does the same when it applies the new revision."
        )


def dependency_candidates() -> list[Any]:
    """Every spec that can require another: services, components, plugins.

    Components carry ``required_plugins`` too, so leaving any kind out
    would let a removal that breaks an installed part slip through.
    """
    return (
        list(SERVICES.values()) + list(COMPONENTS.values()) + list(discover_plugins())
    )


def _remaining_dependents(
    name: str, removing: list[str], answers: dict[str, Any], candidates: list[Any]
) -> list[str]:
    """Installed services, components and plugins requiring ``name`` that stay."""
    return [
        d for d in reverse_dependents(name, candidates, answers) if d not in removing
    ]


def _brings(spec: Any, answers: dict[str, Any]) -> set[str]:
    """The components ``spec`` needs as the project holds it: those it
    declares, and those its options bring (the AI service's inference)."""
    held = typed(spec)
    brought = compute_auto_requires(held, options_in(held, answers))
    return {
        extract_base_component_name(component)
        for component in (*getattr(spec, "required_components", ()), *brought)
    }


def unused_after(
    removing: list[str], answers: dict[str, Any], candidates: list[Any]
) -> list[str]:
    """The components ``removing`` brought that nothing staying in the
    stack needs, and that are still there, with what those needed in
    turn (meetings' runner, and the database under it): named after a
    removal, never removed with it, since the answers do not say who
    added one."""
    here = installed(candidates, answers)
    unused: set[str] = set()
    while True:
        leaving = {*removing, *unused}
        gone: set[str] = set()
        kept: set[str] = set(CORE_COMPONENTS) | leaving
        for spec in here:
            (gone if spec.name in leaving else kept).update(_brings(spec, answers))
        more = {c for c in gone - kept if answer_on(answers, AnswerKeys.include_key(c))}
        if not more:
            return sorted(unused)
        unused |= more


def say_unused(unused: list[str]) -> None:
    """After a removal: what it left that nothing uses (``unused_after``,
    read before it), and the command that removes it."""
    if not unused:
        return
    typer.echo(f"\n{t('remove.unused_components', components=', '.join(unused))}")
    typer.echo(t("remove.unused_remove_hint", components=",".join(unused)))


def _refuse(message: str, forced: str, force: bool) -> None:
    """Stop the removal with ``message``, or with ``--force`` warn
    (``forced``) and go on."""
    if force:
        brand.warn(forced)
        return
    brand.error(message, err=True)
    typer.echo(f"   {t('remove.still_required_hint')}", err=True)
    raise typer.Exit(1)


def refuse_dependents(
    removing: list[str],
    answers: dict[str, Any],
    force: bool,
    candidates: list[Any],
) -> None:
    """Refuse removing a part something staying installed requires.

    ``--force`` removes it anyway, with a warning naming what still needs it.
    """
    for name in removing:
        dependents = _remaining_dependents(name, removing, answers, candidates)
        if not dependents:
            continue
        found = {"name": repr(name), "dependents": ", ".join(map(repr, dependents))}
        _refuse(
            t("remove.still_required", **found),
            t("remove.forcing_required", **found),
            force,
        )


def refuse_stranded_rag(
    removing: list[str], answers: dict[str, Any], force: bool
) -> None:
    """Refuse removing the inference component RAG embeds through: the AI
    service needs it by its options (``stack_rules.stranded``), which no
    spec declares."""
    if ComponentNames.INFERENCE not in removing:
        return
    if stranded(answers, {**answers, AnswerKeys.INFERENCE: False}):
        found = {
            "name": repr(ComponentNames.INFERENCE),
            "dependents": repr(AnswerKeys.SERVICE_AI),
        }
        _refuse(
            t("remove.still_required", **found),
            t("remove.forcing_required", **found),
            force,
        )


def _translated_desc(name: str, fallback: str) -> str:
    """Get translated description for a component, with fallback."""
    key = f"component.{name}"
    result = t(key)
    return result if result != key else fallback


def remove_command(
    components: str | None = typer.Argument(
        None,
        help=lazy_t("remove.help_arg_components"),
    ),
    interactive: bool = typer.Option(
        False,
        "--interactive",
        "-i",
        help=lazy_t("common.help_interactive_components"),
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
    Remove components from an existing Aegis Stack project.

    This command removes component files and updates project configuration.
    WARNING: This operation deletes files and cannot be easily undone!

    Examples:
        - aegis remove scheduler
        - aegis remove worker,database
        - aegis remove scheduler --project-path ../my-project
        - aegis --verbose remove worker (show detailed file operations)

    Note: Core components (backend, frontend) cannot be removed.

    Global options: Use --verbose/-v before the command for detailed output.
    """

    typer.echo(t("remove.title"))
    typer.echo("=" * 50)

    # Resolve project path
    target_path = Path(project_path).resolve()

    # Validate it's a Copier project
    validate_copier_project(target_path, "remove")

    typer.echo(t("remove.project", path=target_path))

    # Check version compatibility between CLI and project template
    validate_version_compatibility(target_path, command_name="remove", force=force)

    # Validate components argument or interactive mode
    if not interactive and not components:
        brand.error(t("remove.error_no_args"), err=True)
        typer.echo(f"   {t('remove.usage_hint')}", err=True)
        typer.echo(f"   {t('remove.interactive_hint')}", err=True)
        raise typer.Exit(1)

    # Plugin / service dispatch — single-name args only. Services
    # forward to the existing remove-service implementation (Phase 2
    # of #771: unify the entry point, defer the implementation-merge).
    if components and len(split_bracket_list(components)) == 1:
        if _resolve_plugin(components) is not None:
            _uninstall_plugin(components, target_path, yes, force)
            return

        if extract_base_service_name(components) in SERVICES:
            from .remove_service import remove_service_command

            remove_service_command(
                services=components,
                interactive=False,
                project_path=str(target_path),
                yes=yes,
                force=force,
            )
            return

    # Interactive mode
    if interactive:
        if components:
            brand.warn(t("shared.interactive_ignores_args"))

        from ..cli.interactive import interactive_component_remove_selection

        selected_components = interactive_component_remove_selection(target_path)

        if not selected_components:
            brand.success(f"\n{t('remove.no_selected')}")
            raise typer.Exit(0)

        # Convert to comma-separated string for existing logic
        components = ",".join(selected_components)

        # Auto-confirm in interactive mode (user already confirmed during selection)
        yes = True

    # Parse and validate components
    assert components is not None  # Already validated by check above
    named = parse_comma_separated_list(components, "component")

    # Validate components exist
    try:
        # Use the same validation logic as init command
        errors = DependencyResolver.validate_components(named)
        if errors:
            for error in errors:
                brand.error(f"{error}", err=True)
            raise typer.Exit(1)

    except typer.Exit:
        raise
    except Exception as e:
        brand.error(t("remove.validation_failed", error=e), err=True)
        raise typer.Exit(1)

    # Options name what was added, not what to remove: worker[taskiq] is worker.
    selected_components = [extract_base_component_name(c) for c in named]

    # Load existing project configuration
    try:
        existing_answers = load_copier_answers(target_path)
    except Exception as e:
        brand.error(t("remove.load_config_failed", error=e), err=True)
        raise typer.Exit(1)

    # Check which components are currently enabled
    not_enabled = []
    components_to_remove = []

    for component in selected_components:
        # Check if component is core (cannot be removed)
        if component in CORE_COMPONENTS:
            brand.warn(t("remove.cannot_remove_core", component=component))
            continue

        # Check if component is enabled
        include_key = AnswerKeys.include_key(component)
        if not existing_answers.get(include_key):
            not_enabled.append(component)
        else:
            components_to_remove.append(component)

    if not_enabled:
        typer.echo(t("remove.not_enabled", components=", ".join(not_enabled)))

    if not components_to_remove:
        brand.success(t("remove.nothing_to_remove"))
        raise typer.Exit(0)

    candidates = dependency_candidates()

    # Auto-remove redis if worker is being removed (redis has no standalone functionality)
    # Don't remove redis if cache component is using it
    if (
        ComponentNames.WORKER in components_to_remove
        and ComponentNames.REDIS not in components_to_remove
        and existing_answers.get(AnswerKeys.REDIS)
        and not existing_answers.get(
            AnswerKeys.CACHE
        )  # Future: cache component may use redis
        and not _remaining_dependents(
            ComponentNames.REDIS, components_to_remove, existing_answers, candidates
        )
    ):
        components_to_remove.append(ComponentNames.REDIS)
        typer.echo(t("remove.auto_remove_redis"))

    refuse_dependents(components_to_remove, existing_answers, force, candidates)
    refuse_stranded_rag(components_to_remove, existing_answers, force)
    unused = unused_after(components_to_remove, existing_answers, candidates)

    # Check for scheduler with sqlite backend - warn about persistence
    if ComponentNames.SCHEDULER in components_to_remove:
        scheduler_backend = existing_answers.get(AnswerKeys.SCHEDULER_BACKEND)
        if scheduler_backend == StorageBackends.SQLITE:
            brand.warn(f"\n{t('remove.scheduler_persistence_warn')}")
            typer.echo(f"   {t('remove.scheduler_persistence_detail')}")
            typer.echo(f"   {t('remove.scheduler_db_remains')}")
            typer.echo()
            typer.echo(f"   {t('remove.scheduler_keep_hint')}")
            typer.echo(f"   {t('remove.scheduler_remove_hint')}")
            typer.echo()

    # Show what will be removed
    brand.warn(f"\n{t('remove.components_to_remove')}")
    for component in components_to_remove:
        if component in COMPONENTS:
            desc = _translated_desc(component, COMPONENTS[component].description)
            typer.echo(f"   • {component}: {desc}")

    if MIGRATION_SPECS.keys() & set(components_to_remove):
        validate_database_is_free(target_path)

    # Confirm before proceeding
    typer.echo()
    brand.warn(t("remove.warning_delete"))
    typer.echo(f"   {t('remove.commit_hint')}")
    typer.echo()

    if not yes and not typer.confirm(t("remove.confirm")):
        brand.error(t("shared.operation_cancelled"))
        raise typer.Exit(0)

    # Run manual removal for each component
    try:
        updater = ManualUpdater(target_path)

        # Remove each component sequentially
        for component in components_to_remove:
            typer.echo(f"\n{t('remove.removing', component=component)}")

            # Remove the component
            result = updater.remove_component(component)

            if not result.success:
                brand.error(
                    t(
                        "remove.failed_component",
                        component=component,
                        error=result.error_message,
                    ),
                    err=True,
                )
                raise typer.Exit(1)

            # Show results
            if result.files_deleted:
                brand.success(
                    f"   {t('remove.removed_files', count=len(result.files_deleted))}"
                )
            if result.warn_held():
                return

        brand.success(f"\n{t('remove.success')}")
        Messages.print_next_steps()
        say_unused(unused)

    except typer.Exit:
        raise
    except Exception as e:
        brand.error(f"\n{t('remove.failed', error=e)}", err=True)
        raise typer.Exit(1)
