"""
Init command implementation.
"""

import os
import shutil
import stat
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import typer

from ..blueprints import BLUEPRINTS, Blueprint
from ..cli import brand
from ..cli.build_plan import BuildPlan, resolve_build_plan
from ..cli.callbacks import (
    apply_service_option_handlers,
    validate_and_resolve_components,
    validate_and_resolve_services,
)
from ..cli.guided import (
    MIN_HEIGHT,
    MIN_WIDTH,
    GuidedBuildError,
    run_guided_init_flow,
)
from ..cli.interactive import (
    get_skip_llm_sync_selection,
    interactive_project_selection,
)
from ..cli.utils import detect_scheduler_backend
from ..cli.validators import validate_project_name
from ..config.defaults import (
    DEFAULT_PYTHON_VERSION,
    GITHUB_TEMPLATE_URL,
)
from ..constants import StorageBackends
from ..core.ai_service_parser import BACKENDS, FRAMEWORKS, PROVIDERS
from ..core.component_utils import (
    extract_base_component_name,
)
from ..core.components import (
    COMPONENTS,
    CORE_COMPONENTS,
    ComponentType,
)
from ..core.post_gen_tasks import next_steps
from ..core.selection import (
    SelectionError,
    blueprint_flags,
    blueprint_rule,
    build_replay_command,
    check_components,
    check_services,
    python_version_rule,
    stack_components,
)
from ..core.services import SERVICES
from ..core.template_generator import TemplateGenerator
from ..i18n import lazy_t, t

# Build services help text dynamically from constants
_SERVICES_HELP = lazy_t(
    "init.help_opt_services",
    services=", ".join(sorted(SERVICES)),
    frameworks="|".join(sorted(FRAMEWORKS)),
    backends="|".join(sorted(BACKENDS)),
    providers="|".join(sorted(PROVIDERS)),
)


def _is_reparse_point(path: Path) -> bool:
    """Return True if *path* is a symlink or Windows directory junction."""
    if path.is_symlink():
        return True
    if sys.platform == "win32":
        try:
            return bool(
                os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            )
        except OSError:
            return False
    return False


def _remove_existing_project(project_path: Path) -> None:
    """Remove an existing project dir, tolerating git background races."""
    import errno

    typer.echo(t("init.removing_dir", path=project_path))

    def _ignore_vanished(
        remove: Callable[[str], object], path: str, exc_info: object
    ) -> None:
        # Two symmetric races against background git activity
        # (pack-refs, gc, fsmonitor) on a ``.git`` we just created:
        #
        # 1. A file is enumerated then unlinked by git before we
        #    can ``unlink`` it ourselves. Manifests as
        #    ``FileNotFoundError`` — safe to ignore, the walk has
        #    already done the work.
        # 2. New files appear inside a directory between our walk
        #    and the final ``rmdir`` of that directory, leaving it
        #    non-empty. Manifests as ``OSError`` with
        #    ``errno.ENOTEMPTY``. Re-rmtree the offending subdir;
        #    its fresh contents will get cleaned up. The recursion
        #    is bounded by how many times git can race us, which
        #    in practice is once.
        exc = exc_info[1] if isinstance(exc_info, tuple) else None
        if isinstance(exc, FileNotFoundError):
            return
        if isinstance(exc, OSError) and exc.errno == errno.ENOTEMPTY:
            shutil.rmtree(path, onerror=_ignore_vanished)
            return
        if isinstance(exc, PermissionError):
            # Git's objects are read-only, which Windows will not delete.
            os.chmod(path, stat.S_IWRITE)
            remove(path)
            return
        raise exc  # type: ignore[misc]

    shutil.rmtree(project_path, onerror=_ignore_vanished)


def _fits_guided() -> bool:
    """Whether the full-screen setup can run here: it needs a real, big-enough
    terminal (raw keys + alternate screen). Anything else — CI, piped stdin,
    tiny terminals, Windows (no ``termios``) — gets the quick prompts."""
    term = shutil.get_terminal_size()
    return (
        sys.platform != "win32"
        and sys.stdin.isatty()
        and sys.stdout.isatty()
        and term.columns >= MIN_WIDTH
        and term.lines >= MIN_HEIGHT
    )


def _print_guided_receipt(
    plan: BuildPlan, project_path: Path, python_version: str
) -> None:
    """Persistent scrollback summary after the guided experience closes.

    The full journey lived in the (ephemeral) alternate screen; this is
    the part worth keeping: what was built, how to run it, how to rebuild
    it. Reuses the post-gen i18n strings so quick and guided stay in step.
    """
    typer.echo()
    brand.success(t("postgen.ready"), bold=True)
    for line in next_steps(project_path):
        typer.echo(line)
    typer.echo()
    _print_replay(plan.project_name, plan.components, plan.services, python_version)


def _print_replay(
    project_name: str, components: list[str], services: list[str], python_version: str
) -> None:
    """The replay hint: the exact command that recreates this stack
    without the prompts."""
    from rich.console import Console
    from rich.text import Text

    from ..cli.brand import AEGIS_TEAL

    brand.muted(t("init.replay_hint"))
    replay = build_replay_command(project_name, components, services, python_version)
    # Text, not markup interpolation: bracket syntax like worker[taskiq]
    # would be parsed (and swallowed) as rich markup tags. soft_wrap: emit
    # one logical line. Rich would otherwise hard-wrap to the terminal
    # width with REAL newlines, breaking copy-paste of the command;
    # soft-wrapped output copies clean even when it displays across
    # multiple rows.
    Console(highlight=False).print(
        Text(f"   {replay}", style=AEGIS_TEAL), soft_wrap=True
    )


def _show_config_and_confirm(
    project_name: str,
    selected_components: list[str],
    selected_services: list[str],
    template_gen: TemplateGenerator,
    yes: bool,
) -> None:
    """Quick-mode preview: the terminal config dump plus the [Y/n] confirm.

    The guided flow renders the same information as its REVIEW screen and
    skips this entirely.
    """
    typer.echo()
    brand.muted(t("init.config_title"), bold=True)
    typer.echo(f"   {brand.muted_text(t('init.config_name'))} {project_name}")
    typer.echo(
        f"   {brand.muted_text(t('init.config_core'))} {', '.join(CORE_COMPONENTS)}"
    )

    # Show selected components, grouped by type so the labels stay true:
    # an optional frontend is not infrastructure.
    def _selected_of_type(component_type: ComponentType) -> list[str]:
        out = []
        for name in selected_components:
            # Handle database[engine] format
            base_name = extract_base_component_name(name)
            if base_name in COMPONENTS and COMPONENTS[base_name].type == component_type:
                out.append(name)
        return out

    for label_key, group in (
        ("init.config_infra", _selected_of_type(ComponentType.INFRASTRUCTURE)),
        ("init.config_web_frontend", _selected_of_type(ComponentType.FRONTEND)),
    ):
        if group:
            typer.echo(f"   {brand.muted_text(t(label_key))} {', '.join(group)}")

    # Show selected services
    if selected_services:
        typer.echo(
            f"   {brand.muted_text(t('init.config_services'))} {', '.join(selected_services)}"
        )

    # Show template files that will be generated
    template_files = template_gen.get_template_files()
    if template_files:
        brand.muted("\n" + t("init.component_files"), bold=True)
        for file_path in template_files:
            typer.echo(f"   • {file_path}")

    # Show entrypoints that will be created
    entrypoints = template_gen.get_entrypoints()
    if entrypoints:
        brand.muted("\n" + t("init.entrypoints"), bold=True)
        for entrypoint in entrypoints:
            typer.echo(f"   • {entrypoint}")

    # Show worker queues that will be created
    worker_queues = template_gen.get_worker_queues()
    if worker_queues:
        brand.muted("\n" + t("init.worker_queues"), bold=True)
        for queue in worker_queues:
            typer.echo(f"   • {queue}")

    # Show dependency information using template generator
    deps = template_gen._get_pyproject_deps()
    if deps:
        brand.muted("\n" + t("init.dependencies"), bold=True)
        for dep in deps:
            typer.echo(f"   • {dep}")

    # Confirm before proceeding
    typer.echo()
    if not yes and not typer.confirm(t("init.confirm_create"), default=True):
        brand.error(t("init.cancelled"))
        raise typer.Exit(0)


def init_command(
    ctx: typer.Context,
    project_name: str = typer.Argument(..., help=lazy_t("init.help_arg_name")),
    components: str | None = typer.Option(
        None,
        "--components",
        "-c",
        callback=validate_and_resolve_components,
        help=lazy_t("init.help_opt_components"),
    ),
    services: str | None = typer.Option(
        None,
        "--services",
        "-s",
        callback=validate_and_resolve_services,
        help=_SERVICES_HELP,
    ),
    blueprint: str | None = typer.Option(
        None,
        "--blueprint",
        "-b",
        help=lazy_t("init.help_opt_blueprint"),
    ),
    from_answers: str | None = typer.Option(
        None,
        "--from",
        help=lazy_t("init.help_opt_from"),
    ),
    python_version: str = typer.Option(
        DEFAULT_PYTHON_VERSION,
        "--python-version",
        help=lazy_t("init.help_opt_python"),
    ),
    interactive: bool = typer.Option(
        True,
        "--interactive/--no-interactive",
        "-i/-ni",
        help=lazy_t("common.help_interactive_components"),
    ),
    force: bool = typer.Option(
        False, "--force", "-f", help=lazy_t("init.help_opt_force")
    ),
    output_dir: str | None = typer.Option(
        None,
        "--output-dir",
        "-o",
        help=lazy_t("init.help_opt_directory"),
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help=lazy_t("common.help_yes")),
    to_version: str | None = typer.Option(
        None,
        "--to-version",
        help=lazy_t("init.help_opt_template_version"),
    ),
    skip_llm_sync: bool = typer.Option(
        False,
        "--skip-llm-sync",
        help=lazy_t("init.help_opt_no_llm_sync"),
    ),
    dev: bool = typer.Option(
        False,
        "--dev",
        help=lazy_t("init.help_opt_dev"),
    ),
    guided: bool = typer.Option(
        True,
        "--guided/--quick",
        help=(
            "Full-screen guided setup (the default). --quick uses the "
            "classic one-line prompts instead."
        ),
    ),
) -> None:
    """
    Initialize a new Aegis Stack project with battle-tested component combinations.

    This command creates a complete project structure with your chosen components,
    ensuring all dependencies and configurations are compatible and tested.

    Examples:
        - aegis init my-app
        - aegis init my-app --components redis,worker
        - aegis init my-app --components redis,worker,scheduler,database --no-interactive
        - aegis init my-app --services auth --no-interactive
    """  # noqa

    # Validate project name first
    validate_project_name(project_name)

    if rule := python_version_rule(python_version):
        brand.error(rule, err=True)
        raise typer.Exit(1)

    if from_answers is not None:
        if (
            components is not None
            or services is not None
            or blueprint is not None
            or any(
                getattr(ctx.get_parameter_source(opt), "name", None) == "COMMANDLINE"
                for opt in ("components", "services", "blueprint")
            )
        ):
            brand.error(t("init.from_answers_conflict"), err=True)
            raise typer.Exit(1)

        if not from_answers.strip():
            brand.error(t("init.from_answers_missing", path=from_answers), err=True)
            raise typer.Exit(1)

        import uuid

        import yaml

        from ..core.copier_manager import (
            generate_with_copier_from_answers,
            load_answers_for_init,
        )

        source_path = Path(from_answers)
        try:
            answers_file_path, raw_answers, plugin_names = load_answers_for_init(
                source_path
            )
        except FileNotFoundError as e:
            brand.error(t("init.from_answers_missing", path=e), err=True)
            raise typer.Exit(1) from None
        except (OSError, yaml.YAMLError, ValueError) as e:
            brand.error(
                t("init.from_answers_invalid", path=source_path, error=e), err=True
            )
            raise typer.Exit(1) from None

        brand.accent(t("init.title"), bold=True)

        base_output_dir = Path(output_dir) if output_dir else Path.cwd()
        project_slug = project_name.lower().replace(" ", "-").replace("_", "-")
        project_path = base_output_dir / project_slug

        typer.echo(f"{brand.muted_text(t('init.location'))} {project_path.resolve()}")
        typer.echo(
            f"{brand.muted_text(t('init.from_answers_source'))} {answers_file_path.resolve()}"
        )
        if to_version:
            typer.echo(f"{brand.muted_text(t('init.template_version'))} {to_version}")

        template_path = os.getenv("AEGIS_TEMPLATE_PATH")
        if template_path:
            from ..core.copier_updater import get_template_root

            try:
                template_root = get_template_root(template_path)
            except ValueError as e:
                brand.error(str(e), err=True)
                raise typer.Exit(1) from None
            brand.warn(
                t(
                    "update.local_template_pinned",
                    path=f"git+file://{template_root}",
                    url=GITHUB_TEMPLATE_URL,
                )
            )

        target_exists = project_path.exists() or _is_reparse_point(project_path)
        if target_exists:
            if not force:
                brand.error(t("init.dir_exists", path=project_path), err=True)
                typer.echo(f"   {t('init.dir_exists_hint')}", err=True)
                raise typer.Exit(1)
            if _is_reparse_point(project_path) or not project_path.is_dir():
                brand.error(
                    t(
                        "init.error",
                        error=f"Target path is not a regular directory: {project_path}",
                    ),
                    err=True,
                )
                raise typer.Exit(1)
            if answers_file_path.resolve().is_relative_to(project_path.resolve()):
                brand.error(t("init.from_answers_inside_target"), err=True)
                raise typer.Exit(1)
            brand.warn(t("init.overwriting", path=project_path))

        typer.echo()
        if not yes and not typer.confirm(t("init.confirm_create"), default=True):
            brand.error(t("init.cancelled"))
            raise typer.Exit(0)

        backup_path: Path | None = None
        if force and target_exists:
            backup_path = (
                base_output_dir / f".{project_slug}.aegis-backup-{uuid.uuid4().hex[:8]}"
            )
            try:
                project_path.rename(backup_path)
            except OSError as e:
                brand.error(t("init.error", error=e), err=True)
                raise typer.Exit(1) from None

        typer.echo()
        brand.accent(t("init.creating", name=project_name), bold=True)

        try:
            generate_with_copier_from_answers(
                project_name,
                raw_answers,
                base_output_dir,
                vcs_ref=to_version,
                skip_llm_sync=skip_llm_sync,
                dev_mode=dev,
                template_path=template_path,
            )
        except Exception as e:
            if backup_path is not None and backup_path.exists():
                if project_path.exists() or _is_reparse_point(project_path):
                    if _is_reparse_point(project_path):
                        try:
                            project_path.unlink()
                        except OSError:
                            project_path.rmdir()
                    elif project_path.is_dir():
                        _remove_existing_project(project_path)
                    else:
                        project_path.unlink()
                backup_path.rename(project_path)
            brand.error(t("init.error", error=e), err=True)
            raise typer.Exit(1) from None

        if backup_path is not None and backup_path.exists():
            _remove_existing_project(backup_path)

        if plugin_names:
            typer.echo()
            brand.warn(t("init.from_answers_plugins"))
            for plugin_name in plugin_names:
                typer.echo(f"   aegis add {plugin_name}")
        return

    brand.accent(t("init.title"), bold=True)

    # Determine output directory
    base_output_dir = Path(output_dir) if output_dir else Path.cwd()
    project_path = base_output_dir / project_name

    typer.echo(f"{brand.muted_text(t('init.location'))} {project_path.resolve()}")

    if to_version:
        typer.echo(f"{brand.muted_text(t('init.template_version'))} {to_version}")

    # AEGIS_TEMPLATE_PATH, as ``aegis update`` reads it: an installed CLI
    # pointed at a checkout renders that, not a clone of GitHub. Checked
    # here, before a question is asked or --force removes anything.
    template_path = os.getenv("AEGIS_TEMPLATE_PATH")
    if template_path:
        from ..core.copier_updater import get_template_root

        try:
            template_root = get_template_root(template_path)
        except ValueError as e:
            brand.error(str(e), err=True)
            raise typer.Exit(1) from None
        brand.warn(
            t(
                "update.local_template_pinned",
                path=f"git+file://{template_root}",
                url=GITHUB_TEMPLATE_URL,
            )
        )

    # Check if directory already exists
    if project_path.exists():
        if not force:
            brand.error(t("init.dir_exists", path=project_path), err=True)
            typer.echo(f"   {t('init.dir_exists_hint')}", err=True)
            raise typer.Exit(1)
        else:
            brand.warn(t("init.overwriting", path=project_path))

    # Blueprint expansion: run the selection engine headlessly with the
    # blueprint answering, then treat the result exactly like explicit
    # --components/--services (which win where given). Service bracket
    # options flow through the same handlers as typed flags.
    # Interactive component selection
    # Note: components is list[str] after callback, despite str annotation
    selected_components = cast(list[str], components) if components else []
    selected_services = cast(list[str], services) if services else []
    components_given = components is not None
    services_given = services is not None

    full_screen = interactive and guided and _fits_guided()
    preset: Blueprint | None = None
    if blueprint is not None:
        if rule := blueprint_rule(blueprint):
            brand.error(rule, err=True)
            raise typer.Exit(1)
        preset = BLUEPRINTS[blueprint]
        # The guided flow takes the preset, so the plan is reviewed on screen
        # before building. Without it (--no-interactive, --quick, a terminal it
        # cannot open in) it is expanded here, as does mixing it with explicit
        # --components/--services (those win, and the guided flow only runs
        # when neither was given). The expansion fills the resolved lists
        # directly - the raw option params keep their real (str | None)
        # type and are never reassigned.
        if not full_screen or components_given or services_given:
            own_components, own_services = blueprint_flags(blueprint)
            # Through the same checks as typed flags.
            try:
                if not components_given:
                    selected_components = (
                        check_components(own_components) if own_components else []
                    )
                    components_given = True
                if not services_given:
                    selected_services = (
                        check_services(own_services) if own_services else []
                    )
                    services_given = True
                    apply_service_option_handlers(selected_services)
            except SelectionError as e:
                for rule in e.rules:
                    brand.error(rule, err=True)
                raise typer.Exit(1) from None
    scheduler_backend = StorageBackends.MEMORY  # Default to in-memory scheduler

    # Resolve services to components if services were provided
    # This runs in both interactive and non-interactive modes when --services is specified
    if selected_services:
        try:
            # With explicit --components, every component a service needs
            # must be among them; without, the services bring theirs.
            stack = stack_components(
                selected_components if components_given else None, selected_services
            )
        except SelectionError as e:
            brand.error(t("init.compat_errors"), err=True)
            for rule in e.rules:
                typer.echo(f"   • {rule}", err=True)
            if e.missing:
                typer.echo(
                    t(
                        "init.suggestion_add",
                        components=",".join(
                            sorted(set(selected_components + e.missing))
                        ),
                    ),
                    err=True,
                )
                typer.echo(f"   {t('init.suggestion_remove')}", err=True)
            typer.echo(f"   {t('init.suggestion_interactive')}", err=True)
            raise typer.Exit(1) from None
        if not components_given and stack:
            brand.warn(t("init.services_require", components=", ".join(sorted(stack))))
        selected_components = stack

    # Auto-detect scheduler backend when components are specified
    if selected_components:
        scheduler_backend = detect_scheduler_backend(selected_components)
        if scheduler_backend != StorageBackends.MEMORY:
            brand.warn(t("init.auto_detected_scheduler", backend=scheduler_backend))

    if interactive and not components_given and not services_given:
        if full_screen:
            # The full-screen experience end to end: welcome, questions,
            # REVIEW (replacing the config dump + [Y/n]), the build itself
            # (output captured; a building screen holds the frame), and the
            # DONE card. Same engine, same resolution, same generation —
            # only the rendering differs. A compact receipt persists in
            # normal scrollback afterwards.
            project_path = base_output_dir / project_name

            from ..core.build_reporter import BuildReporter

            def _guided_builder(plan: "BuildPlan", reporter: BuildReporter) -> Path:
                if force and project_path.exists():
                    _remove_existing_project(project_path)
                from ..core.copier_manager import generate_with_copier

                assert plan.template_gen is not None
                generate_with_copier(
                    plan.template_gen,
                    base_output_dir,
                    vcs_ref=to_version,
                    skip_llm_sync=skip_llm_sync or get_skip_llm_sync_selection(),
                    dev_mode=dev,
                    reporter=reporter,
                    template_path=template_path,
                )
                return project_path

            try:
                plan, _ = run_guided_init_flow(
                    project_name,
                    python_version,
                    yes=yes,
                    blueprint=preset,
                    builder=_guided_builder,
                    replay_command=lambda p: build_replay_command(
                        p.project_name, p.components, p.services, python_version
                    ),
                )
            except GuidedBuildError as exc:
                # The screen is gone; put the full captured build log and
                # the error into persistent scrollback.
                if exc.log.strip():
                    typer.echo(exc.log)
                brand.error(t("init.error", error=exc.__cause__), err=True)
                raise typer.Exit(1) from exc

            _print_guided_receipt(plan, project_path, python_version)
            return
        else:
            (
                selected_components,
                scheduler_backend,
                interactive_services,
                interactive_skip_llm_sync,
            ) = interactive_project_selection()
            # Use interactive selection if user chose to skip (overrides CLI default)
            if interactive_skip_llm_sync:
                skip_llm_sync = True

            plan = resolve_build_plan(
                project_name,
                selected_components,
                scheduler_backend,
                list(set(selected_services + interactive_services)),
                python_version,
            )
            selected_components = plan.components
            selected_services = plan.services

            if plan.auto_added_components:
                brand.warn(
                    "\n"
                    + t(
                        "init.auto_added_deps",
                        deps=", ".join(plan.auto_added_components),
                    )
                )
            if plan.service_component_map:
                brand.warn("\n" + t("init.auto_added_by_services"))
                for comp, requiring_services in plan.service_component_map.items():
                    services_str = ", ".join(requiring_services)
                    typer.echo(
                        f"   • {comp} {brand.muted_text(t('init.required_by', services=services_str))}"
                    )
        template_gen = plan.template_gen
        assert template_gen is not None
    else:
        # Non-interactive: callbacks already validated and resolved.
        template_gen = TemplateGenerator(
            project_name,
            list(selected_components),
            scheduler_backend,
            selected_services,
            python_version,
        )

    # Show selected configuration and confirm. (The guided flow never
    # reaches here: it reviews, builds, and returns inside its branch.)
    _show_config_and_confirm(
        project_name, selected_components, selected_services, template_gen, yes
    )

    # Handle force overwrite by completely removing existing directory
    project_path = base_output_dir / project_name
    if force and project_path.exists():
        _remove_existing_project(project_path)

    # Create project using Copier template engine
    typer.echo()
    brand.accent(t("init.creating", name=project_name), bold=True)

    try:
        from ..core.copier_manager import generate_with_copier

        generate_with_copier(
            template_gen,
            base_output_dir,
            vcs_ref=to_version,
            skip_llm_sync=skip_llm_sync,
            dev_mode=dev,
            template_path=template_path,
        )

        # Note: Comprehensive setup output is now handled by the post-generation hook
        # which provides better status reporting and automated setup

        typer.echo()
        _print_replay(
            project_name, list(selected_components), selected_services, python_version
        )

    except Exception as e:
        brand.error(t("init.error", error=e), err=True)
        raise typer.Exit(1)
