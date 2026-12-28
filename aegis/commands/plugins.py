"""
``aegis plugins`` CLI commands (#769).

Inspection surface for the plugin system. Built on ``discover_plugins``
(#768) and ``check_compat`` (this PR), so the same metadata declared on
every ``PluginSpec`` (R1-R4-A) renders into a useful pre-flight tool —
not just a passive list of names.

Commands:

* ``aegis plugins list``   tabular view of in-tree + external plugins,
                            with per-row compat status when invoked in
                            an Aegis project (or via ``--project-path``).
* ``aegis plugins info``   detailed view of one plugin: options,
                            migrations, files, CLI surface, and (in a
                            project) what adding it would do.
* ``aegis plugins search``  searches the directory at aegis-stack.io
                            (``core.plugins.registry``).

There is intentionally no ``aegis plugins install``. Putting an external
plugin's bytes on disk is ``pip install aegis-stack-<name>`` (or ``uv
pip install …``) — wrapping that adds no value, and the meaningful work
of integrating a plugin into a *project* (rendering files, running
migrations, updating answers, wiring config / DI / routes) lives in the
unified ``aegis add`` verb (#771). Project-configuration is the product;
disk-install is a precondition external plugins happen to need.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import typer
from rich.markup import escape as _escape

from ..cli import brand
from ..constants import AnswerKeys, Messages
from ..core import project_deps
from ..core.components import COMPONENTS
from ..core.parts import options_of
from ..core.plugins.compat import CompatStatus, check_compat
from ..core.plugins.discovery import discover_plugin_cli_apps, discover_plugins
from ..core.plugins.naming import dist_name, package_name
from ..core.plugins.spec import PluginKind, PluginSpec
from ..core.post_gen_tasks import stack_holds_sqlite
from ..core.services import SERVICES
from ..i18n import lazy_t, t

plugins_app = typer.Typer(
    name="plugins",
    help=lazy_t("plugins.help"),
    no_args_is_help=True,
)


# ---------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------


def _all_specs() -> tuple[list[PluginSpec], list[PluginSpec]]:
    """Return ``(in_tree_specs, external_specs)``.

    Both groups are sorted alphabetically by ``spec.name`` so CLI output
    stays deterministic across invocations and across machines (entry-
    point discovery order is install-order-dependent and not stable).
    """
    in_tree = sorted(
        list(SERVICES.values()) + list(COMPONENTS.values()),
        key=lambda s: s.name,
    )
    external = sorted(discover_plugins(), key=lambda s: s.name)
    return in_tree, external


def _resolve_answers(project_path: Path | None) -> dict | None:
    """Load ``.copier-answers.yml`` for the given project, or ``None``.

    Auto-detects a project at the cwd when ``project_path`` is None and
    a ``.copier-answers.yml`` exists there. Otherwise returns ``None``
    (compat checks degrade to ``NOT_IN_PROJECT``).

    Exception handling is narrow: ``FileNotFoundError`` returns ``None``
    silently (the existence check above usually catches this, but
    ``load_copier_answers`` may raise it on race). Genuine read or
    parse failures (``OSError``, ``yaml.YAMLError``) emit a stderr
    warning so the user knows compat checks were skipped — but we
    don't bail with a non-zero exit, since this is an inspection
    command and the rest of the listing is still useful.
    """
    import yaml

    candidate = project_path or Path.cwd()
    answers_file = candidate / AnswerKeys.ANSWERS_FILENAME
    if not answers_file.exists():
        return None
    try:
        from ..core.copier_manager import load_copier_answers

        return load_copier_answers(candidate)
    except FileNotFoundError:
        return None
    except (OSError, yaml.YAMLError) as exc:
        brand.warn(
            t("plugins.cannot_read_answers", path=answers_file, error=exc), err=True
        )
        return None


def _status_marker(status: CompatStatus) -> str:
    """Single-character glyph for each compat status."""
    return {
        CompatStatus.IN_TREE: f"[{brand.AEGIS_TEAL}]●[/]",
        CompatStatus.READY: f"[{brand.AEGIS_TEAL}]✓[/]",
        CompatStatus.ALREADY_INSTALLED: f"[{brand.AEGIS_TEAL_DARK}]●[/]",
        CompatStatus.MISSING_COMPONENT: f"[{brand.AEGIS_WARNING}]⚠[/]",
        CompatStatus.MISSING_SERVICE: f"[{brand.AEGIS_WARNING}]⚠[/]",
        CompatStatus.MISSING_PLUGIN: f"[{brand.AEGIS_WARNING}]⚠[/]",
        CompatStatus.CONFLICT: f"[{brand.AEGIS_ERROR}]✗[/]",
        CompatStatus.NOT_IN_PROJECT: "[dim]·[/dim]",
    }.get(status, "?")


def _queue_with_numbers(queue: Any) -> str:
    """``media (2 jobs)`` for a wiring that ships numbers, else its name."""
    numbers = [
        f"{queue.concurrency} jobs" if queue.concurrency is not None else "",
        f"backed up after {queue.max_wait_seconds}s"
        if queue.max_wait_seconds is not None
        else "",
    ]
    detail = ", ".join(n for n in numbers if n)
    return f"{queue.name} ({detail})" if detail else queue.name


def _kind_label(spec: PluginSpec) -> str:
    return spec.kind.value if isinstance(spec.kind, PluginKind) else str(spec.kind)


def _core_command_reserved_names() -> set[str]:
    """Names already taken by core CLI commands and groups.

    Mirrors the reserved set passed at mount time in
    ``aegis/__main__.py:_mount_plugin_cli_apps`` so that ``aegis plugins
    info``'s ``CLI: yes/no`` indicator matches what would actually
    happen if the plugin's CLI sub-app were mounted. Lazy-imports
    ``aegis.__main__`` to avoid a circular at module load — by the time
    any CLI command runs, ``__main__`` is fully imported.
    """
    from aegis.__main__ import app

    reserved = {cmd.name for cmd in app.registered_commands if cmd.name}
    reserved.update(grp.name for grp in app.registered_groups if grp.name)
    return reserved


# ---------------------------------------------------------------------
# `aegis plugins list`
# ---------------------------------------------------------------------


@plugins_app.command("list", help=lazy_t("plugins.help_list"))
def plugins_list_command(
    project_path: Path | None = typer.Option(
        None,
        "--project-path",
        "-p",
        help=lazy_t("plugins.help_opt_list_project_path"),
    ),
    verbose: bool = typer.Option(
        False, "--verbose", "-v", help=lazy_t("plugins.help_opt_list_verbose")
    ),
) -> None:
    """List installed plugins and their compatibility with this project."""
    from rich.console import Console
    from rich.table import Table

    in_tree, external = _all_specs()
    answers = _resolve_answers(project_path)
    discovered_names = {s.name for s in external}
    console = Console()

    def _add_section(title: str, specs: list[PluginSpec], in_tree_flag: bool) -> None:
        if not specs:
            return
        table = Table(title=title, show_lines=False, expand=False)
        table.add_column("", style="bold", no_wrap=True)
        table.add_column(t("plugins.col_name"), style=brand.AEGIS_TEAL)
        table.add_column(t("plugins.col_version"))
        table.add_column(t("plugins.col_kind"))
        if verbose:
            table.add_column(t("plugins.col_description"), overflow="fold")
        table.add_column(t("plugins.col_status"), overflow="fold")

        for spec in specs:
            report = check_compat(
                spec,
                answers,
                is_in_tree=in_tree_flag,
                discovered_plugin_names=discovered_names,
            )
            # Plugin-supplied strings (name/description/detail) get escaped
            # because Rich treats literal ``[...]`` as markup tags. Status
            # markers are core-controlled and stay raw so their colour
            # markup still applies.
            row = [
                _status_marker(report.status),
                _escape(spec.name),
                _escape(spec.version),
                _escape(_kind_label(spec)),
            ]
            if verbose:
                row.append(_escape(spec.description))
            row.append(_escape(report.detail))
            table.add_row(*row)
        console.print(table)

    _add_section(t("plugins.section_in_tree"), in_tree, in_tree_flag=True)
    _add_section(t("plugins.section_external"), external, in_tree_flag=False)

    if not external:
        console.print(f"\n[dim]{t('plugins.no_external_installed')}[/dim]")


# ---------------------------------------------------------------------
# `aegis plugins info`
# ---------------------------------------------------------------------


@plugins_app.command("info", help=lazy_t("plugins.help_info"))
def plugins_info_command(
    name: str = typer.Argument(..., help=lazy_t("plugins.help_arg_info_name")),
    project_path: Path | None = typer.Option(
        None,
        "--project-path",
        "-p",
        help=lazy_t("plugins.help_opt_info_project_path"),
    ),
) -> None:
    """Show detailed information about a single plugin."""
    from rich.console import Console
    from rich.panel import Panel

    console = Console()
    in_tree, external = _all_specs()

    is_in_tree = False
    spec: PluginSpec | None = None
    for s in in_tree:
        if s.name == name:
            spec, is_in_tree = s, True
            break
    if spec is None:
        for s in external:
            if s.name == name:
                spec = s
                break

    if spec is None:
        console.print(
            f"[{brand.AEGIS_ERROR}]{t('plugins.not_installed_named', name=name)}[/]"
        )
        all_names = sorted(s.name for s in in_tree + external)
        if all_names:
            console.print(
                f"[dim]{t('plugins.available_list', names=', '.join(all_names))}[/dim]"
            )
        raise typer.Exit(code=1)

    answers = _resolve_answers(project_path)
    discovered_names = {s.name for s in external}
    report = check_compat(
        spec,
        answers,
        is_in_tree=is_in_tree,
        discovered_plugin_names=discovered_names,
    )

    # Pass the reserved set so the CLI indicator matches mount-time
    # reality: a plugin whose name collides with a core command (init,
    # add, deploy, ...) is filtered out at mount and reported here as
    # "CLI: no" rather than misleading users with "CLI: yes".
    cli_apps = discover_plugin_cli_apps(_core_command_reserved_names())
    has_cli = name in cli_apps

    lines: list[str] = []
    # Plugin-supplied strings (name/description) get escaped so a plugin
    # whose metadata happens to contain ``[brackets]`` doesn't get its
    # name eaten by Rich's markup parser. Core-controlled markup tags
    # (`[bold ...]`, brand hex tags, …) stay raw.
    header = f"[bold {brand.AEGIS_TEAL}]{_escape(spec.name)}[/] {_escape(spec.version)}"
    if is_in_tree:
        header += f"  [{brand.AEGIS_TEAL}]{t('plugins.label_first_party')}[/]"
    elif spec.verified:
        header += f"  [{brand.AEGIS_TEAL}]{t('plugins.label_verified')}[/]"
    else:
        header += f"  [{brand.AEGIS_WARNING}]{t('plugins.label_unverified')}[/]"
    lines.append(header)
    lines.append(f"[dim]{_escape(spec.description)}[/dim]")
    lines.append("")
    lines.append(f"  {t('plugins.label_kind'):<15} {_kind_label(spec)}")
    if spec.type is not None:
        type_value = getattr(spec.type, "value", str(spec.type))
        lines.append(f"  {t('plugins.label_type'):<15} {type_value}")

    if spec.required_components:
        lines.append(
            f"  {t('plugins.label_requires_components'):<15} "
            f"{_escape(', '.join(spec.required_components))}"
        )
    if spec.recommended_components:
        lines.append(
            f"  {t('plugins.label_recommends_components'):<15} "
            f"{_escape(', '.join(spec.recommended_components))}"
        )
    if spec.required_services:
        lines.append(
            f"  {t('plugins.label_requires_services'):<15} "
            f"{_escape(', '.join(spec.required_services))}"
        )
    if spec.required_plugins:
        lines.append(
            f"  {t('plugins.label_requires_plugins'):<15} "
            f"{_escape(', '.join(spec.required_plugins))}"
        )
    if spec.conflicts:
        lines.append(
            f"  {t('plugins.label_conflicts'):<15} {_escape(', '.join(spec.conflicts))}"
        )
    if spec.pyproject_deps:
        # Module-level _escape import handles deps like
        # ``python-jose[cryptography]==3.3.0`` that contain literal
        # square brackets Rich would otherwise treat as markup.
        deps_preview = ", ".join(_escape(d) for d in spec.pyproject_deps[:5])
        more = (
            " " + t("plugins.deps_more", count=len(spec.pyproject_deps) - 5)
            if len(spec.pyproject_deps) > 5
            else ""
        )
        lines.append(f"  {t('plugins.label_python_deps'):<15} {deps_preview}{more}")
    if spec.wiring.agent_tools:
        tools = ", ".join(
            f"{_escape(tool.name)} ({_escape(tool.effect)})"
            for tool in spec.wiring.agent_tools
        )
        lines.append(f"  {t('plugins.label_agent_tools'):<15} {tools}")
    if spec.worker_queues:
        queues = ", ".join(
            _escape(queue if isinstance(queue, str) else _queue_with_numbers(queue))
            for queue in spec.worker_queues
        )
        lines.append(f"  {t('plugins.label_worker_queues'):<15} {queues}")
    if spec.docker_packages:
        packages = ", ".join(_escape(p) for p in spec.docker_packages)
        lines.append(f"  {t('plugins.label_docker_packages'):<15} {packages}")
    if spec.docker_steps:
        steps = ", ".join(_escape(s) + ".sh" for s in spec.docker_steps)
        lines.append(f"  {t('plugins.label_docker_steps'):<15} {steps}")

    lines.append("")
    if options := options_of(spec):
        lines.append(f"[bold]{t('plugins.section_options')}[/bold]")
        for opt in options:
            mode = getattr(opt.mode, "value", str(opt.mode))
            choices = _escape(", ".join(opt.choices)) if opt.choices else "—"
            default = (
                _escape(str(opt.default)) if opt.default not in (None, []) else "—"
            )
            auto = f" {t('plugins.option_auto_requires')}" if opt.auto_requires else ""
            lines.append(
                f"  {_escape(opt.name):<10} {_escape(f'[{mode}]'):<9}  "
                f"{t('plugins.option_choices')} {choices}  "
                f"{t('plugins.option_default')} {default}{auto}"
            )
        lines.append("")

    file_count = len(spec.files.primary) if spec.files else 0
    migration_count = len(spec.migrations)
    lines.append(
        "  " + t("plugins.info_files", files=file_count, migrations=migration_count)
    )
    # Two different surfaces: the command the plugin adds to the generated
    # project (``cli_name``), and a sub-app mounted into ``aegis`` itself.
    none = t("plugins.cli_none")
    lines.append(
        "  "
        + t(
            "plugins.info_cli",
            project=_escape(spec.cli_name) if spec.cli_name else none,
            aegis=f"aegis {_escape(name)}" if has_cli else none,
        )
    )

    lines.append("")
    lines.append(
        f"[bold]{t('plugins.section_compat')}[/bold]  "
        f"{_status_marker(report.status)} {_escape(report.detail)}"
    )

    console.print(Panel("\n".join(lines), expand=False))


# ---------------------------------------------------------------------
# `aegis plugins update` (#772)
# ---------------------------------------------------------------------


def _installed_plugin_entries(answers: dict) -> list[dict]:
    """Return only dict-shaped entries from ``answers["_plugins"]``.

    Mirrors the normalisation in ``ManualUpdater.add_plugin`` /
    ``remove_plugin`` so update operates on the same view of state.

    Pre-Round-8 ``_plugins`` data could be a list of strings
    (``"scraper>=1.0"``); those entries lack the version + wiring
    payload the update flow needs. We warn the user with a
    re-add hint instead of silently dropping them.
    """
    raw = answers.get("_plugins") or []
    if not isinstance(raw, list):
        return []

    legacy_strings = [item for item in raw if isinstance(item, str)]
    if legacy_strings:
        brand.warn(
            t(
                "plugins.update_legacy_strings",
                entries=", ".join(repr(s) for s in legacy_strings),
            ),
            err=True,
        )
    return [p for p in raw if isinstance(p, dict)]


def _resolve_installed_spec(name: str) -> tuple[PluginSpec, str] | None:
    """Match ``name`` against the currently *installed* plugin set
    (i.e. what ``discover_plugins`` returns post-``pip install -U``).

    Returns ``(spec, module_name)`` if found, else ``None``. The module
    name is required by ``ManualUpdater.add_plugin`` to locate the
    plugin's template tree.
    """
    from importlib.metadata import entry_points

    for plugin in discover_plugins():
        if plugin.name != name:
            continue
        for ep in entry_points(group="aegis.plugins"):
            try:
                loader = ep.load()
                # Mirror ``plugin_discovery._load_plugin_spec``:
                # entry-points may export a factory callable OR a
                # ``PluginSpec`` instance directly. Calling an instance
                # would crash, so branch on ``callable``.
                ep_spec = loader() if callable(loader) else loader
            except Exception:
                continue
            if getattr(ep_spec, "name", None) == plugin.name:
                module_name = ep.value.split(":")[0].split(".")[0]
                return (plugin, module_name)
        # Defensive only — discovery populated this spec from one of
        # the entry points above, so the matched-ep path should always
        # return. If somehow not, ``plugin.name`` is the best guess
        # and template resolution will surface a clear error.
        return (plugin, plugin.name)
    return None


@plugins_app.command("update", help=lazy_t("plugins.help_update"))
def plugins_update_command(
    plugin_name: str | None = typer.Argument(
        None,
        help=lazy_t("plugins.help_arg_update_name"),
    ),
    all_: bool = typer.Option(
        False,
        "--all",
        help=lazy_t("plugins.help_opt_update_all"),
    ),
    project_path: str = typer.Option(
        ".",
        "--project-path",
        "-p",
        help=lazy_t("common.help_project_path_full"),
    ),
    yes: bool = typer.Option(
        False, "--yes", "-y", help=lazy_t("common.help_yes_plural")
    ),
    force: bool = typer.Option(
        False,
        "--force",
        "-f",
        help=lazy_t("plugins.help_opt_update_force"),
    ),
) -> None:
    """Re-render an installed plugin's templates at its currently
    pip-installed version.

    Workflow: plugin author publishes a new version of
    ``aegis-stack-foo`` to PyPI; user runs
    ``pip install -U aegis-stack-foo`` to pull the new bits onto
    disk; this command re-runs the project-configure step so the
    plugin's updated templates / wiring / migrations land in the
    project tree. Only plugins whose pip-installed version differs
    from the project's recorded version actually re-render.

    The recorded version (``_plugins[i].version``) is updated even
    when nothing visibly changes, so a re-run on identical bits is a
    no-op.
    """
    from ..core.copier_manager import load_copier_answers
    from ..core.manual_updater import ManualUpdater

    if not all_ and not plugin_name:
        brand.error(t("plugins.update_need_target"), err=True)
        raise typer.Exit(1)
    if all_ and plugin_name:
        brand.error(t("plugins.update_either_not_both"), err=True)
        raise typer.Exit(1)

    target_path = Path(project_path).resolve()
    try:
        answers = load_copier_answers(target_path)
    except FileNotFoundError as e:
        brand.error(str(e), err=True)
        raise typer.Exit(1) from e

    installed = _installed_plugin_entries(answers)
    if not installed:
        brand.warn(t("plugins.update_no_plugins_installed"))
        return

    targets: list[dict]
    if all_:
        targets = installed
    else:
        targets = [p for p in installed if p.get("name") == plugin_name]
        if not targets:
            brand.error(t("plugins.update_not_in_project", name=plugin_name), err=True)
            typer.echo("   " + t("plugins.update_use_list_hint"))
            raise typer.Exit(1)

    # Check disk vs. recorded version for each target. We touch the
    # ManualUpdater only for plugins whose pip-installed bits actually
    # differ — otherwise the op is a no-op and we say so.
    updated: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []
    rebuild = False
    database_held = stack_holds_sqlite(target_path)

    for entry in targets:
        name = entry.get("name", "")
        recorded_version = entry.get("version", "0.0.0")

        resolved = _resolve_installed_spec(name)
        if resolved is None:
            failed.append(
                (
                    name,
                    t(
                        "plugins.update_not_pip_installed",
                        name=name,
                        dist=dist_name(name),
                    ),
                )
            )
            continue

        installed_spec, module_name = resolved
        installed_version = installed_spec.version

        if installed_version == recorded_version:
            skipped.append(
                t(
                    "plugins.update_already_at",
                    name=name,
                    version=installed_version,
                )
            )
            continue

        # Aegis-version compat (#777). Plugin authors may have
        # tightened the supported aegis range in the new version
        # (e.g. dropped support for older CLI majors). Refuse the
        # update unless ``--force`` overrides.
        from ..core.plugins.compat import check_aegis_version_compat

        compatible, error_msg = check_aegis_version_compat(installed_spec)
        if not compatible:
            if force:
                brand.warn(t("plugins.update_forcing", error=error_msg))
            else:
                failed.append((name, error_msg))
                continue
        if installed_spec.migrations and database_held:
            failed.append((name, t("postgen.db_in_use")))
            continue

        typer.echo(
            "\n"
            + t(
                "plugins.update_progress",
                name=name,
                old=recorded_version,
                new=installed_version,
            )
        )
        if not yes and not typer.confirm(
            t("plugins.update_confirm_apply", name=name), default=True
        ):
            skipped.append(t("plugins.update_skipped_by_user", name=name))
            continue

        installed = project_deps.dependencies(target_path)
        updater = ManualUpdater(target_path)
        # ``add_plugin`` is idempotent: a same-named entry replaces
        # the old one, shared files regenerate, plugin templates re-render.
        # That's exactly the update operation.
        result = updater.add_plugin(
            spec=installed_spec,
            plugin_module_name=module_name,
            plugin_options=entry.get("options") or None,
        )
        if result.warn_held():
            continue
        if result.success:
            updated.append(f"{name} → {installed_version}")
            rebuild = rebuild or project_deps.dependencies(target_path) != installed
        else:
            failed.append((name, result.error_message or "unknown error"))

    # Summary
    typer.echo()
    if updated:
        brand.success(t("plugins.update_summary_updated", count=len(updated)))
        for line in updated:
            typer.echo(f"   • {line}")
        Messages.print_rebuild(rebuild)
    if skipped:
        typer.echo(t("plugins.update_summary_skipped", count=len(skipped)))
        for line in skipped:
            typer.echo(f"   • {line}")
    if failed:
        brand.error(t("plugins.update_summary_failed", count=len(failed)), err=True)
        for name, msg in failed:
            brand.error(f"   • {name}: {msg}", err=True)
        raise typer.Exit(1)


# ---------------------------------------------------------------------
# `aegis plugins create` (#774)
# ---------------------------------------------------------------------


@plugins_app.command("create", help=lazy_t("plugins.help_create"))
def plugins_create_command(
    name: str = typer.Argument(
        ...,
        help=lazy_t("plugins.help_arg_create_name"),
    ),
    target_dir: str = typer.Option(
        ".",
        "--target-dir",
        "-d",
        help=lazy_t("plugins.help_opt_create_target"),
    ),
    author: str = typer.Option(
        "",
        "--author",
        help=lazy_t("plugins.help_opt_create_author"),
    ),
    description: str = typer.Option(
        "",
        "--description",
        help=lazy_t("plugins.help_opt_create_description"),
    ),
    repository: str = typer.Option(
        "",
        "--repository",
        help=lazy_t("plugins.help_opt_create_repository"),
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help=lazy_t("common.help_yes")),
) -> None:
    """Scaffold a new ``aegis-stack-<name>`` Python package.

    Generates a self-contained, pip-installable plugin project under
    ``<target-dir>/aegis-stack-<name>``. After creation:

    \b
        cd aegis-stack-<name>
        pip install -e .
        aegis plugins list   # plugin shows up under "External plugins"

    The scaffold ships with a minimal ``PluginSpec``, a placeholder
    template tree, a Makefile (``make check`` / ``make test``), a
    pre-commit config, and a GitHub Actions test workflow — all
    matching the conventions ``aegis add`` / ``aegis plugins update``
    expect at install time.
    """
    from ..core.plugins.scaffold import scaffold_plugin, validate_plugin_name

    try:
        validate_plugin_name(name)
    except ValueError as e:
        brand.error(str(e), err=True)
        raise typer.Exit(1) from e

    target = Path(target_dir).resolve()
    if not target.is_dir():
        brand.error(t("plugins.create_target_missing", target=target), err=True)
        raise typer.Exit(1)

    output_root = target / dist_name(name)
    if output_root.exists():
        brand.error(t("plugins.create_already_exists", output=output_root), err=True)
        typer.echo(
            "   " + t("plugins.create_pick_different"),
            err=True,
        )
        raise typer.Exit(1)

    typer.echo(t("plugins.create_starting", name=name))
    typer.echo(f"   {t('plugins.create_label_target')} {output_root}")
    default_marker = t("plugins.create_default_marker")
    typer.echo(f"   {t('plugins.create_label_author')} {author or default_marker}")
    desc_default = description or f"Aegis Stack plugin: {name}"
    typer.echo(f"   {t('plugins.create_label_description')} {desc_default}")
    if not yes and not typer.confirm(t("plugins.create_confirm"), default=True):
        brand.warn(t("plugins.create_cancelled"))
        raise typer.Exit(0)

    written = scaffold_plugin(
        name,
        target,
        author=author,
        description=description,
        repository=repository,
    )

    brand.success(
        "\n" + t("plugins.create_success", count=len(written), output=output_root)
    )
    typer.echo("\n" + t("plugins.create_next_steps_header"))
    typer.echo(f"   cd {output_root}")
    typer.echo("   pip install -e .")
    typer.echo(
        f"   aegis plugins list   # {t('plugins.create_next_steps_confirm_comment')}"
    )
    spec_file = f"src/{package_name(name)}/plugin.py"
    typer.echo(f"   # {t('plugins.create_next_steps_edit_comment', path=spec_file)}")


# ---------------------------------------------------------------------
# `aegis plugins search`
# ---------------------------------------------------------------------


@plugins_app.command("search", help=lazy_t("plugins.help_search"))
def plugins_search_command(
    keyword: str = typer.Argument("", help=lazy_t("plugins.help_arg_search_keyword")),
) -> None:
    """Search the plugin directory at aegis-stack.io.

    Lists what is published, marks what is already installed here, and
    says how to add the rest. Installing stays ``pip``'s job.
    """
    from rich.console import Console
    from rich.table import Table

    from ..core.plugins.registry import SITE_URL, RegistryError, search_registry

    directory = f"{SITE_URL}/plugins"
    try:
        found = search_registry(keyword)
    except RegistryError as e:
        brand.error(t("plugins.search_failed", error=e), err=True)
        typer.echo(t("plugins.search_browse", url=directory), err=True)
        raise typer.Exit(1) from None

    if not found:
        typer.echo(
            t("plugins.search_no_results", keyword=keyword)
            if keyword
            else t("plugins.search_empty")
        )
        return

    installed = {spec.name for spec in discover_plugins()}
    table = Table(title=t("plugins.search_title", url=directory), expand=False)
    table.add_column("", style="bold", no_wrap=True)
    table.add_column(t("plugins.col_name"), no_wrap=True)
    table.add_column(t("plugins.col_version"), no_wrap=True)
    table.add_column(t("plugins.col_status"), no_wrap=True)
    table.add_column(t("plugins.search_col_aegis"), no_wrap=True)
    table.add_column(t("plugins.col_description"))
    for plugin in found:
        here = plugin.install_name in installed
        table.add_row(
            "\u2713" if here else "\u00b7",
            _escape(plugin.install_name),
            _escape(plugin.latest_version),
            t(
                "plugins.search_verified"
                if plugin.verified
                else "plugins.search_community"
            )
            + (f", {t('plugins.search_installed')}" if here else ""),
            _escape(plugin.aegis_version),
            _escape(plugin.summary),
        )
    Console().print(table)

    to_add = [p for p in found if p.install_name not in installed]
    if to_add:
        typer.echo("\n" + t("plugins.search_install_header"))
        for plugin in to_add:
            typer.echo(
                f"   pip install {plugin.name}  &&  aegis add {plugin.install_name}"
            )
