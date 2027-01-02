"""
Manual project update mechanism (Copier-lite).

This module provides manual component addition/removal without relying on
Copier's git-dependent update mechanism. It directly renders Jinja2 templates
and copies files to the target project.
"""

import json
import logging
import re
import shutil
import subprocess
from collections.abc import Iterable
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

import typer
from jinja2 import TemplateNotFound
from pydantic import BaseModel, Field

from aegis.constants import (
    AnswerKeys,
    AuthLevels,
    WorkerBackends,
)
from aegis.i18n import t

from ..cli import brand
from . import project_deps
from .auth_service_parser import auth_level_answers
from .component_files import (
    JINJA_EXTENSION,
    MIGRATION_SKILL_FILE,
    PROJECT_SLUG_PLACEHOLDER,
    SERVICES_CARD_FILE,
    dependent_files,
    get_component_cleanup_paths,
    get_component_files,
    get_copier_defaults,
    get_cross_spec_scope,
    get_installed_owned_paths,
    get_shared_scope,
    get_template_path,
    group_on,
    is_binary_asset,
    project_path_for,
    shows_services_card,
)
from .component_utils import extract_base_service_name
from .copier_manager import is_copier_project, load_copier_answers
from .copier_updater import (
    analyze_conflict_files,
    conflict_lines,
    get_current_template_commit,
    pending_path,
    template_repo_url,
    template_tree_args,
    template_tree_at_remote,
)
from .feature_detection import detect_existing_features, fill_answers
from .file_manifest import apply_cleanup_path
from .plugins.composer import PLUGINS_ANSWER_KEY
from .plugins.template_resolver import plugin_tree_files
from .render_diff import FilePolicy, RenderDiffEngine, build_template_env
from .stack_rules import evals_rule, stranded
from .template_cleanup import ruff_fix_files, run_ruff_on_text
from .verbosity import verbose_print

if TYPE_CHECKING:  # import cycle at runtime; see _spec_for
    from .plugins.spec import PluginSpec

logger = logging.getLogger(__name__)

# An add that stopped on conflicts, and the command that completes it.
PENDING_ADD = "aegis-add-pending.json"
FINISH_ADD = "aegis add-service --finish"

# Constants
COPIER_ANSWERS_HEADER = (
    "# Changes here will be overwritten by Copier; NEVER EDIT MANUALLY\n"
)

# Where a plugin upgrade snapshots files it is about to replace.
# ``.aegis/`` is local-only scratch, already gitignored in generated
# projects alongside ``deploy.yml`` / ``email-setup.json``.
PLUGIN_BACKUP_DIR = Path(".aegis") / "plugin-backups"
DEFAULT_PLUGIN_BACKUP_LABEL = "previous"
# Characters allowed in a backup-directory path segment. Anything else is
# replaced, so a value that reaches the filesystem can never escape
# PLUGIN_BACKUP_DIR via ``/`` or ``..``.
_UNSAFE_PATH_SEGMENT_CHARS = re.compile(r"[^A-Za-z0-9._-]")


def _safe_path_segment(value: str) -> str:
    """Reduce ``value`` to something safe to use as one path segment.

    ``spec.name`` and the recorded plugin version both reach the
    filesystem as ``.aegis/plugin-backups/<name>/<version>/``, and neither
    is validated on the install path — ``validate_plugin_name`` only guards
    ``aegis plugins create``, so a pip-installed plugin's ``spec.name`` is
    whatever its ``get_spec()`` returned, and the version is read back from
    the user-editable ``.copier-answers.yml``. A stray ``/`` or ``..`` in
    either would put the snapshot somewhere unintended.

    Not a security boundary — a hostile plugin already executed arbitrary
    code the moment its ``get_spec()`` was called. This is robustness: it
    keeps an odd-but-innocent name or version (``1.0/rc1``) from writing
    outside the backup directory, and it degrades to a readable name
    rather than raising, because losing a *backup location* is not worth
    failing an install over.
    """
    cleaned = _UNSAFE_PATH_SEGMENT_CHARS.sub("_", value).strip(".")
    return cleaned or "unnamed"


# Files with conditional content that should be regenerated when components change.
# These files are not user-editable and contain Jinja conditionals that depend on
# which components/services are enabled.
REGENERATE_ON_COMPONENT_CHANGE = {
    "app/components/backend/api/deps.py",
    "app/components/backend/api/routing.py",
}


def _true_flags(answers: dict[str, Any]) -> dict[str, Any]:
    """Marker inference only ever asserts what it can see; a flag it
    cannot confirm stays as the project recorded it."""
    return {k: v for k, v in answers.items() if v is not False}


# The project's queryspy baseline, and the key queryspy sorts its entries by.
QUERYSPY_BASELINE_FILE = ".queryspy-baseline.json"
_QUERYSPY_ENTRY_ORDER = ("kind", "label", "file", "function")


def _is_empty_stub(path: Path) -> bool:
    """Return True if the file at ``path`` has no meaningful Python content.

    Files left behind by a previous init where the owning service's
    templates were gated off render as 0-byte or whitespace-only files.
    ``add_component`` should treat them as fresh rather than preserve
    them as "user files." See issue #686 — Failure A.
    """
    if path.name == "__init__.py":
        return False
    try:
        return not path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        # OSError: races with linting/formatting tools rewriting the file.
        # UnicodeDecodeError: file is binary or non-UTF-8 — treat as
        # non-empty so we never mistake unreadable content for a stub.
        return False


# Directories that should never be swept. Some contain authored content
# that may legitimately be empty (alembic version stubs), some contain
# tooling artefacts (.venv, .git, __pycache__).
_SWEEP_SKIP_DIRS = frozenset(
    {
        ".venv",
        ".git",
        "__pycache__",
        "node_modules",
        "versions",  # alembic/versions
        "__snapshots__",
    }
)


def comment_out_env_keys(env_path: Path, keys: set[str], note: str) -> list[str]:
    """Comment out each line of ``env_path`` that sets one of ``keys``.

    The settings a removal took away: the app's Settings refuse a key they
    do not declare, so left set they stop the app starting. Each run of
    such lines gets ``note`` above it; the values stay in the comments.
    Returns the keys commented out.
    """
    if not keys or not env_path.is_file():
        return []
    out: list[str] = []
    done: list[str] = []
    in_run = False
    for line in env_path.read_text().split("\n"):
        name = line.split("=", 1)[0].strip()
        if "=" in line and not line.lstrip().startswith("#") and name in keys:
            if not in_run:
                out.append(f"# {note}")
            out.append(f"# {line}")
            done.append(name)
            in_run = True
        else:
            out.append(line)
            in_run = False
    if done:
        env_path.write_text("\n".join(out))
    return done


def sweep_empty_stubs(project_path: Path, only: set[str] | None = None) -> list[str]:
    """Delete 0-byte / whitespace-only ``.py`` files under ``project_path``.

    Whole-file Jinja gates (``{% if include_X %}...{% endif %}``) render
    empty files at init time when the gate is False. Those stubs are
    invisible to per-component manifests, so a later ``add-service``
    won't touch them and the project crashes at import time. This sweep
    is the safety net: any empty ``.py`` that survives generation is
    not authored content, so we delete it. See issue #686 — Failure A.

    ``__init__.py`` files are preserved (empty is the *expected* state
    for a package marker). Skips ``.venv``, ``.git``, ``__pycache__``,
    ``node_modules``, ``alembic/versions/`` (one-line stubs are valid
    there), and snapshot directories. Removes any parent directory that
    becomes empty as a result.

    ``only`` limits the sweep to those project-relative paths: an add passes
    what its templates can produce, so an empty module of the project's own
    (an older stack's ``app/main.py``) is not taken for a stub.

    Returns the list of deleted paths, relative to ``project_path``.
    """
    deleted: list[str] = []
    affected_parents: set[Path] = set()

    for path in project_path.rglob("*.py"):
        # Symlinks are not ours to delete — skip.
        if path.is_symlink():
            continue
        if any(
            part in _SWEEP_SKIP_DIRS for part in path.relative_to(project_path).parts
        ):
            continue
        rel = path.relative_to(project_path).as_posix()
        if only is not None and rel not in only:
            continue
        if not _is_empty_stub(path):
            continue
        try:
            path.unlink()
        except OSError:
            continue
        deleted.append(rel)
        affected_parents.add(path.parent)

    # Walk parents bottom-up; an emptied dir may empty its own parent.
    for parent in sorted(affected_parents, key=lambda p: len(p.parts), reverse=True):
        current = parent
        while current != project_path and current.exists():
            try:
                if any(current.iterdir()):
                    break
                current.rmdir()
            except OSError:
                break
            current = current.parent

    return deleted


class PluginRenderResult(BaseModel):
    """Outcome of rendering one plugin's template tree into a project."""

    written: list[str] = Field(
        default_factory=list, description="Project-relative paths rendered"
    )
    replaced: list[str] = Field(
        default_factory=list,
        description=(
            "Paths whose existing content differed from the incoming render "
            "and was snapshotted to .aegis/plugin-backups/ before being "
            "overwritten. Empty on a first install or a no-op re-render."
        ),
    )


class UpdateResult(BaseModel):
    """Result of a component update operation."""

    component: str = Field(description="Component that was updated")
    files_modified: list[str] = Field(
        default_factory=list, description="Files that were created/modified"
    )
    files_deleted: list[str] = Field(
        default_factory=list, description="Files that were deleted"
    )
    files_skipped: list[str] = Field(
        default_factory=list, description="Files that already existed and were skipped"
    )
    shared_files_updated: list[str] = Field(
        default_factory=list, description="Shared template files that were regenerated"
    )
    shared_files_backed_up: list[str] = Field(
        default_factory=list,
        description="Shared files that were backed up before update",
    )
    shared_files_need_manual_merge: list[str] = Field(
        default_factory=list, description="Shared files that need manual merging"
    )
    plugins_rerendered: list[str] = Field(
        default_factory=list,
        description="Installed plugins whose trees were re-rendered",
    )
    specs_needing_update: list[str] = Field(
        default_factory=list,
        description="Installed specs whose files gate on this component and "
        "cannot be re-rendered here; the user runs aegis update",
    )
    success: bool = Field(description="Whether the operation succeeded")
    error_message: str | None = Field(
        default=None, description="Error message if operation failed"
    )
    held: str | None = Field(
        default=None,
        description="Done, its schema held for conflicts: what to resolve "
        "and the command that finishes it (FINISH_ADD)",
    )

    def warn_held(self) -> bool:
        """Say what a held schema waits for, if it is held: the command is
        not done with this part yet."""
        if self.held:
            brand.warn("\n" + self.held)
        return bool(self.held)


class ManualUpdater:
    """
    Manual project updater that bypasses Copier's update mechanism.

    This class provides component addition/removal by:
    1. Reading current state from .copier-answers.yml
    2. Rendering Jinja2 templates with updated context
    3. Copying rendered files to project
    4. Updating .copier-answers.yml
    5. Running post-generation tasks
    """

    def __init__(self, project_path: Path):
        """
        Initialize updater for a project.

        Args:
            project_path: Path to the Aegis Stack project

        Raises:
            FileNotFoundError: If project is not a Copier-generated project
        """
        if not is_copier_project(project_path):
            raise FileNotFoundError(
                f"Project at {project_path} was not generated with Copier"
            )

        self.project_path = project_path
        self.template_path = get_template_path()

        # Backfill missing answer keys with copier.yml defaults before any
        # rendering. Without this, undefined variables (e.g. ollama_mode missing
        # from older projects) cause Jinja2 conditionals to inject unrelated
        # component code. See: #504
        copier_defaults = get_copier_defaults()
        persisted = load_copier_answers(project_path)
        self.answers = {**copier_defaults, **persisted}

        # Heal answer-file drift before any shared-file regen consumes
        # ``self.answers``, reading the project as ``aegis update`` does
        # (``fill_answers``): a question the *persisted* file never
        # answered is read off disk (an installed ``include_insights``,
        # issue #686 Failure B), an explicit answer stands, and a part an
        # installed one requires is switched on with a warning.
        filled = fill_answers(persisted, self.reconcile_answers_from_disk())
        if filled != persisted:
            self.answers = {**copier_defaults, **filled}
            self._save_answers(self.answers)

        # Template files are at: template/{{ project_slug }}/... — the env
        # is rooted at the template root. Semantics (trim/lstrip/trailing
        # newline) are centralized in build_template_env.
        self.jinja_env = build_template_env(self.template_path)

    @cached_property
    def _render_diff_engine(self) -> RenderDiffEngine:
        """The answers-diff render engine (aegis-stack#916), reusing this
        updater's own Jinja environment so rendering semantics never
        drift between the two."""
        return RenderDiffEngine(
            jinja_env=self.jinja_env,
            template_root=self.template_path,
            project_path=self.project_path,
        )

    @property
    def _shared_scope(self) -> list[str]:
        """Candidate template paths ``_regenerate_shared_files`` may touch:
        every path no component/service manifest claims
        (``get_shared_scope``, aegis-stack#918/#1448), keeping migration CLI
        tools out while ``alembic/`` is absent and updating them once it
        exists. Owned files on disk whose content depends on the operated
        spec join per call (``get_cross_spec_scope``).
        """
        return get_shared_scope(
            self._aegis_template_paths,
            has_alembic=(self.project_path / "alembic").exists(),
        )

    def add_component(
        self,
        component: str,
        additional_data: dict[str, Any] | None = None,
        *,
        run_post_gen: bool = True,
    ) -> UpdateResult:
        """
        Add a component to the project.

        Args:
            component: Component name (e.g., "scheduler", "worker")
            additional_data: Additional configuration data (e.g., scheduler_backend)
            run_post_gen: When False, skip the trailing ``uv sync`` + ``make fix``
                pass. Used by orchestrators (the plugin resolver flow) that batch
                multiple installs and want to amortise post-gen across the whole
                operation by calling :meth:`run_post_generation_tasks` once at
                the end.

        Returns:
            UpdateResult with files modified/skipped

        Raises:
            ValueError: If component is already enabled or no files found
        """
        files_modified: list[str] = []
        files_skipped: list[str] = []
        shared_files_updated: list[str] = []
        shared_files_backed_up: list[str] = []
        shared_files_need_manual_merge: list[str] = []

        try:
            # Check if already enabled
            include_key = AnswerKeys.include_key(component)
            is_variant_upgrade = self._is_variant_upgrade(component, additional_data)
            if self.answers.get(include_key) is True and not is_variant_upgrade:
                raise ValueError(f"Component '{component}' is already enabled")

            # Merge additional data
            update_data = dict(additional_data or {})
            update_data[include_key] = True
            # A level implies its include_auth_* flags; derive them here so
            # every caller that sets a level lands the same answers.
            if AnswerKeys.AUTH_LEVEL in update_data:
                update_data.update(
                    auth_level_answers(update_data[AnswerKeys.AUTH_LEVEL])
                )

            # A local AI provider chats with the engine of its name, so an
            # engine switch moves it too, and a first add beside one of
            # another name is refused (``services.engine_change``).
            if AnswerKeys.INFERENCE_ENGINE in update_data:
                from .services import engine_change

                installed = self.answers.get(include_key) is True
                update_data.update(
                    engine_change(self.answers, update_data, installed=installed)
                )

            # Update answers with new component
            updated_answers = {**self.answers, **update_data}
            if rule := evals_rule(updated_answers):
                raise ValueError(rule)
            if rule := stranded(self.answers, updated_answers):
                raise ValueError(rule)

            # Pass the post-add answers so option-gated extras (auth org
            # files, htmx auth pages, ai rag/voice, a backend's persistence)
            # are copied exactly when this project's configuration enables
            # them (issue #814).
            component_files = get_component_files(component, answers=updated_answers)
            # And what other installed specs keep only while this one is
            # there (mcp's activity record, with a database).
            component_files += [
                f
                for f in dependent_files(component, updated_answers, expand=True)
                if f not in component_files
            ]
            if is_variant_upgrade:
                # An option upgrade creates only what the new option adds.
                # The service's files from before are the project's: the
                # ones it kept are re-rendered through the shared-file
                # merge below, the ones it deleted stay deleted. A missing
                # file the old answers rendered empty (gated whole-file on
                # the option) was never there to delete.
                before = set(get_component_files(component, answers=self.answers))
                component_files = [
                    f
                    for f in component_files
                    if f not in before
                    or (
                        not (self.project_path / f).exists()
                        and (self._predates(f) or not self._renders(f, self.answers))
                    )
                ]

            from .components import LEGACY_GENERATED_ONLY_FILES

            component_files = [
                f for f in component_files if f not in LEGACY_GENERATED_ONLY_FILES
            ]

            # Some components (like Redis) have no template files - they only
            # configure Docker services and dependencies via shared files
            rendered_files: dict[Path, str | bytes] = {}

            if not component_files:
                verbose_print(
                    f"   Component '{component}' has no template files "
                    f"(configured via shared files only)"
                )
                # Continue to regenerate shared files even if no component files
            else:
                # Render and copy each file for this component
                brand.accent(
                    f"   {t('updater.processing_files', count=len(component_files))}"
                )
                for file_path in component_files:
                    # Convert relative path to template path
                    # copier_files: "app/components/scheduler"
                    # template_file: "{{ project_slug }}/app/components/scheduler.jinja"
                    template_file = f"{PROJECT_SLUG_PLACEHOLDER}/{file_path}"

                    # Try with .jinja extension first, then without
                    content = self._template_content(template_file, updated_answers)

                    if content is not None:
                        # Output path in project
                        output_path = self.project_path / file_path
                        rendered_files[output_path] = content
                    else:
                        brand.warn(f"   Warning: Template not found for: {file_path}")

                # Copy files to project
                for output_path, content in rendered_files.items():
                    # Create parent directories
                    output_path.parent.mkdir(parents=True, exist_ok=True)

                    relative_path = str(output_path.relative_to(self.project_path))

                    # Check for conflicts
                    if output_path.exists():
                        # Existing-but-empty files are empty stubs left behind
                        # by an earlier init where this service's templates
                        # were gated off. They're not user content, so
                        # treat them as fresh and write the rendered body.
                        # See issue #686 — Failure A.
                        is_empty_stub = _is_empty_stub(output_path)
                        if (
                            relative_path in REGENERATE_ON_COMPONENT_CHANGE
                            or is_empty_stub
                        ):
                            self._write_rendered(output_path, content)
                            verbose_print(f"   Regenerated: {relative_path}")
                            files_modified.append(relative_path)
                            continue

                        # For other files, skip existing to preserve user changes
                        verbose_print(f"   Skipping existing file: {relative_path}")
                        files_skipped.append(relative_path)
                        continue

                    # Write file
                    self._write_rendered(output_path, content)
                    verbose_print(f"   Created: {relative_path}")
                    files_modified.append(relative_path)

            # Spec-declared post-render transform, if this component has
            # one (worker's Pattern D backend rename is the only in-tree
            # case). Runs after the component's files are on disk and
            # before shared-file regen, mirroring where init calls it —
            # see PluginSpec.post_render (aegis-stack#921).
            self._run_post_render_hook(component, updated_answers)
            if updated_answers.get(AnswerKeys.WORKER):
                from .post_gen_tasks import resolve_written_backend_variants

                files_modified = resolve_written_backend_variants(
                    self.project_path,
                    files_modified,
                    updated_answers.get(AnswerKeys.WORKER_BACKEND, WorkerBackends.ARQ),
                )

            # Regenerate shared template files with updated component configuration
            (
                shared_files_updated,
                shared_files_backed_up,
                shared_files_need_manual_merge,
            ) = self._regenerate_shared_files(
                updated_answers,
                component,
                include_operated=is_variant_upgrade,
                written=set(files_modified),
            )

            # Cross-spec: the shared cards/__init__.py just regenerated to
            # import ServicesCard if a service is now present — make sure the
            # module it points at exists (it's removed at init when 0 services).
            created_card = self._ensure_services_card(updated_answers)
            if created_card:
                files_modified.append(created_card)

            # Cross-spec: the first migration-bearing service restores the
            # add-model-and-migration skill that init removed (issue #814).
            created_skill = self._ensure_migration_skill(updated_answers)
            if created_skill:
                files_modified.append(created_skill)

            # Update .copier-answers.yml
            self._save_answers(updated_answers)

            # Sweep any empty .py stubs left by whole-file Jinja gates.
            # Must run AFTER shared-file regen — regen may legitimately
            # turn a previously-empty file into a populated one (e.g.
            # auth's deps.py going from gated-off to gated-on). See
            # issue #686 — Failure A.
            from .post_gen_tasks import with_rendered_names

            files_deleted = sweep_empty_stubs(
                self.project_path,
                only=with_rendered_names(set(self._aegis_template_paths)),
            )

            # The template baselines the known repeated queries of the code
            # this add just wrote (and kept); the project's own baseline has not seen it.
            if self._merge_queryspy_baseline(updated_answers, files_modified):
                files_modified.append(QUERYSPY_BASELINE_FILE)

            # Plugin trees are vendored and re-rendered wholesale. Other
            # in-tree specs' files went through the shared regen above with
            # their own merge rules; whatever it could not update (a
            # conflict, or an edited file it preserved) is what still
            # carries the old branch, and its spec is named.
            plugins_rerendered = self._rerender_installed_plugins(updated_answers)
            specs_needing_update = self._specs_left_behind(
                component, shared_files_need_manual_merge, updated_answers
            )

            if run_post_gen:
                self.run_post_generation_tasks()

            return UpdateResult(
                component=component,
                files_modified=files_modified,
                files_skipped=files_skipped,
                files_deleted=files_deleted,
                shared_files_updated=shared_files_updated,
                shared_files_backed_up=shared_files_backed_up,
                shared_files_need_manual_merge=shared_files_need_manual_merge,
                plugins_rerendered=plugins_rerendered,
                specs_needing_update=specs_needing_update,
                success=True,
            )

        except Exception as e:
            return UpdateResult(
                component=component,
                files_modified=files_modified,
                files_skipped=files_skipped,
                success=False,
                error_message=str(e),
            )

    def add_service(
        self,
        service: str,
        additional_data: dict[str, Any] | None = None,
        *,
        run_post_gen: bool = True,
    ) -> UpdateResult:
        """Install a service: write its files, then run its migrations.

        Services are stored alongside components in the registry, so the
        file-rendering half of the install reuses :meth:`add_component`.
        What's different is the **migration tail**: services that ship
        a ``MIGRATION_SPECS`` entry (auth, ai-with-sqlite, insights, ...)
        need ``alembic`` bootstrapped, a versioned migration generated,
        and the migration applied. Without this tail the service's
        answer flag is set but its tables don't exist, and the project
        boots into a SQLAlchemy ``OperationalError`` on first request.

        This is the resolver flow's path (``aegis add <plugin>`` resolving
        ``required_services``); a conflict stops it as it stops
        ``add_service_command``, finishable with ``FINISH_ADD``.

        Args:
            service: Service name (e.g., ``"auth"``, ``"insights"``).
            additional_data: Optional config dict (auth level, AI
                backend, etc.). Pass ``None`` for the defaults a
                transitive plugin dep gets.
            run_post_gen: When False, skip the trailing ``uv sync`` +
                ``make fix`` pass — caller will run them once at the
                end of a batched operation.

        Returns the same :class:`UpdateResult` shape as
        :meth:`add_component`. Migration steps are best-effort: if
        bootstrap or generation raises, the result still reports
        success for the file install (the user can re-run migrations
        manually). A failed ``run_migrations`` is logged but doesn't
        fail the install — matching how ``add_service_command`` handles
        the same case.
        """
        installed = project_deps.dependencies(self.project_path)
        result = self.add_component(service, additional_data, run_post_gen=False)
        if not result.success:
            return result

        # run_migrations failure is non-fatal: the user can ``alembic
        # upgrade head`` later.
        if held := self.write_schema_or_hold([service], installed=installed):
            result.held = held
            return result

        if run_post_gen:
            self.run_post_generation_tasks()
        return result

    def write_schema_or_hold(
        self,
        services: list[str],
        *,
        plugins: list[Any] | None = None,
        drops: list[str] | None = None,
        backup_tag: str | None = None,
        installed: frozenset[str] | None = None,
    ) -> str | None:
        """``write_schema``, unless the add or remove left conflicts: writing
        it imports the app, and a marker breaks that import. Then it is held
        for ``FINISH_ADD``, added to whatever is held already, and what to
        resolve is returned. Every path that writes revisions comes here
        (#2202). ``installed`` is the dependency set before the change."""
        conflicts = analyze_conflict_files(self.project_path)
        if not conflicts:
            if not self.write_schema(services, plugins=plugins, drops=drops):
                brand.warn(t("add_service.migration_failed"))
            return None
        path = pending_path(self.project_path, PENDING_ADD)
        held = json.loads(path.read_text()) if path.exists() else {}
        if installed is None:
            installed = project_deps.dependencies(self.project_path)
        path.write_text(
            json.dumps(
                {
                    "services": _union(held.get("services"), services),
                    "plugins": _union(
                        held.get("plugins"), [p.name for p in plugins or []]
                    ),
                    "drops": _union(held.get("drops"), drops),
                    "backup_tag": held.get("backup_tag") or backup_tag,
                    "installed": held.get("installed") or sorted(installed),
                }
            )
        )
        return (
            t("update.finish_blocked", count=len(conflicts), cmd=FINISH_ADD)
            + "\n"
            + conflict_lines(conflicts)
        )

    def write_schema(
        self,
        services: list[str],
        *,
        plugins: list[Any] | None = None,
        drops: list[str] | None = None,
    ) -> bool:
        """Write and apply the revisions the answers call for: the added
        ``services``' own, init's rule for what else owns tables (a
        component), each given plugin spec's, and a drop revision for each of
        ``drops`` removed; then seed an added AI service's registry.
        Imports the app, so only once no conflict is left
        (``write_schema_or_hold``). Returns whether the migrations applied.

        A built-in service is held to init's rule (AI on the memory backend
        keeps no tables, so no empty alembic/, aegis-stack#1424); a
        plugin's is known only by its MIGRATION_SPECS entry.
        """
        # Lazy import: keeps ``ManualUpdater`` from pulling the
        # migration_generator surface (and its alembic deps) at load time.
        from .migration_generator import (
            MIGRATION_SPECS,
            bootstrap_alembic,
            generate_drop_revision,
            generate_migration,
            generate_missing_migrations,
            generate_plugin_migrations,
            get_services_needing_migrations,
            service_has_migration,
        )
        from .post_gen_tasks import run_migrations, seed_ai_fixtures
        from .services import SERVICES

        needed = get_services_needing_migrations(self.answers)
        migrating = [
            s
            for s in services
            if s in MIGRATION_SPECS and (s not in SERVICES or s in needed)
        ]
        specs = plugins or []
        # What else the answers call for: after a service with tables, or
        # a component (nothing named). Not for a plugin or a drop alone.
        others = bool(migrating) or not (services or plugins or drops)
        if not ((others and needed) or migrating or specs or drops):
            return True
        if not (self.project_path / "alembic").exists():
            brand.accent(f"\n{t('add_service.bootstrap_alembic')}")
            for created in bootstrap_alembic(
                self.project_path, self.jinja_env, self.answers
            ):
                typer.echo(f"   {t('add_service.created_file', file=created)}")
        written: list[Path] = []
        for service in migrating:
            # Answers carry the database engine, which selects the
            # schema-qualified spec variant on Postgres.
            if not service_has_migration(self.project_path, service) and (
                one := generate_migration(self.project_path, service, self.answers)
            ):
                written.append(one)
        # Level-specific revisions the new answers call for (an auth
        # upgrade to org needs auth_rbac and auth_org), and what an added
        # component owns (a persistent scheduler, secrets).
        if others:
            written += generate_missing_migrations(self.project_path, self.answers)
        for spec in specs:
            written += generate_plugin_migrations(self.project_path, spec, self.answers)
        for name in drops or []:
            written += generate_drop_revision(self.project_path, f"remove_{name}")
        for one in written:
            brand.success(f"   {t('add_service.generated_migration', name=one.name)}")
        if not (written or migrating or drops):
            return True

        brand.accent(f"\n{t('add_service.applying_migrations')}")
        if not run_migrations(self.project_path, include_migrations=True):
            return False
        # An added AI service starts with the registry (LLM catalog and
        # default agent) a fresh project gets.
        if AnswerKeys.SERVICE_AI in migrating:
            seed_ai_fixtures(self.project_path)
        return True

    def _drop(self, name: str) -> str | None:
        """The revision retiring removed ``name``'s tables, written and
        applied unless a conflict holds it for ``FINISH_ADD`` (what to say,
        then). A failed one leaves the removal standing: the revision can be
        written once the app starts."""
        from .migration_generator import MigrationGenerationError

        try:
            return self.write_schema_or_hold([], drops=[name])
        except MigrationGenerationError as e:
            brand.warn("   " + t("updater.drop_revision_failed", name=name, error=e))
        return None

    @staticmethod
    def plugin_specs(names: list[str]) -> list[Any]:
        """The installed plugins' specs named in ``names`` (a held record's)."""
        if not names:
            return []
        from .plugins.discovery import discover_plugins

        return [spec for spec in discover_plugins() if spec.name in names]

    def remove_component(self, component: str) -> UpdateResult:
        """
        Remove a component from the project.

        Args:
            component: Component name to remove; options (``ai[sqlite]``)
                are dropped, since the include key alone would otherwise
                match while every file lookup missed

        Returns:
            UpdateResult with files deleted

        Raises:
            ValueError: If component is not enabled
        """
        component = extract_base_service_name(component)
        files_deleted: list[str] = []

        try:
            # Check if enabled
            include_key = AnswerKeys.include_key(component)
            if not self.answers.get(include_key):
                raise ValueError(f"Component '{component}' is not enabled")

            # Removal deletes the complete footprint (primary + every gated
            # extra), so option-specific files (auth org, AI rag/voice,
            # scheduler persistence) don't leak behind — which is why no
            # backend variant is consulted here.
            #
            # Paths stay unexpanded so a directory is removed as a directory:
            # expanding it to the files the template ships would strand
            # anything the project grew since (``__pycache__``, built assets)
            # and leave the tree behind.
            component_files = get_component_cleanup_paths(component) + dependent_files(
                component, self.answers, expand=False
            )

            # Delete each file
            deleted_paths: list[Path] = []

            for file_path in component_files:
                full_path = self.project_path / file_path

                if full_path.exists():
                    relative_path = str(full_path.relative_to(self.project_path))

                    if full_path.is_dir():
                        shutil.rmtree(full_path)
                        verbose_print(f"   Removed directory: {relative_path}")
                    else:
                        full_path.unlink()
                        verbose_print(f"   Removed file: {relative_path}")

                    files_deleted.append(relative_path)
                    deleted_paths.append(full_path)

            # Clean up empty parent directories
            for file_path in deleted_paths:
                parent = file_path.parent
                try:
                    if parent.exists() and not any(parent.iterdir()):
                        parent.rmdir()
                        relative_parent = str(parent.relative_to(self.project_path))
                        verbose_print(f"   Removed empty directory: {relative_parent}")
                except OSError:
                    # Directory not empty or other error, skip
                    pass

            # Update answers
            updated_answers = {**self.answers, include_key: False}

            # Revert answer keys that only mean something while this
            # component is installed, per its spec declaration.
            updated_answers = self._apply_removal_answer_resets(
                component, updated_answers
            )

            # Regenerate shared files BEFORE persisting the new answers, the
            # same order ``add_component`` uses. ``_save_answers`` also
            # reassigns ``self.answers``, and the render-diff engine renders
            # its BASE (pristine baseline) from that: save first and the
            # baseline becomes the post-removal render, so every file that
            # ought to change looks hand-edited, the merge finds base ==
            # ours, and the file is left wired to the component we just
            # deleted. See #869.
            env_before = self._example_keys()
            (
                shared_files_updated,
                shared_files_backed_up,
                shared_files_need_manual_merge,
            ) = self._regenerate_shared_files(updated_answers, component)
            self._retire_env_keys(env_before, component)
            if card := self._retire_services_card(updated_answers):
                files_deleted.append(card)

            # The regen drops alembic once no answer needs it, but the
            # project's revisions stay (its database was built from them),
            # as plugin removal leaves them: keep alembic while they do.
            has_alembic = (self.project_path / "alembic").is_dir()
            if has_alembic:
                from .migration_generator import _pin_alembic

                _pin_alembic(self.project_path)

            # Update .copier-answers.yml
            self._save_answers(updated_answers)

            # Its models are gone, its tables are still in every revision:
            # as plugin removal does, one more revision exports those tables
            # and drops them, so the revisions rebuild the models again.
            from . import migration_generator

            held = None
            if has_alembic and component in migration_generator.MIGRATION_SPECS:
                held = self._drop(component)

            # Run post-generation tasks to clean up dependencies
            self.run_post_generation_tasks()

            return UpdateResult(
                component=component,
                files_deleted=files_deleted,
                shared_files_updated=shared_files_updated,
                shared_files_backed_up=shared_files_backed_up,
                shared_files_need_manual_merge=shared_files_need_manual_merge,
                success=True,
                held=held,
            )

        except Exception as e:
            return UpdateResult(
                component=component,
                files_deleted=files_deleted,
                success=False,
                error_message=str(e),
            )

    def _example_keys(self) -> set[str]:
        """The keys ``.env.example`` names, set or commented."""
        example = self.project_path / ".env.example"
        if not example.exists():
            return set()
        return set(self._extract_env_vars(example.read_text()))

    def _retire_env_keys(self, before: set[str], removed: str) -> None:
        """Comment out in ``.env`` what removing ``removed`` took out of
        ``.env.example`` (``before`` its keys until then)."""
        retired = comment_out_env_keys(
            self.project_path / ".env",
            before - self._example_keys(),
            t("updater.env_note", name=removed),
        )
        if retired:
            brand.muted("   " + t("updater.env_retired", keys=", ".join(retired)))

    def _extract_env_vars(self, content: str) -> dict[str, str]:
        """
        Extract environment variable names and values from .env.example content.

        Args:
            content: Content of .env.example file

        Returns:
            Dictionary mapping variable names to their values (or empty string if commented)
        """
        env_vars: dict[str, str] = {}

        for line in content.split("\n"):
            line = line.strip()

            # Skip blank lines
            if not line:
                continue

            # Handle commented variable definitions FIRST (e.g., "# REDIS_URL=...")
            if line.startswith("# ") and "=" in line:
                var_line = line[2:].strip()  # Remove "# " prefix
                if "=" in var_line:
                    var_name = var_line.split("=")[0].strip()
                    var_value = var_line.split("=", 1)[1].strip()
                    env_vars[var_name] = var_value
                continue

            # Skip other comment-only lines (section headers, descriptions, etc.)
            if line.startswith("#"):
                continue

            # Handle active variable definitions (e.g., "REDIS_URL=...")
            if "=" in line:
                var_name = line.split("=")[0].strip()
                var_value = line.split("=", 1)[1].strip()
                env_vars[var_name] = var_value

        return env_vars

    def _run_ruff(
        self, src: str, check_select: str | None, rel_path: str | None = None
    ) -> str | None:
        """Run ruff over ``src`` and return the result, or None on any failure.

        ``check_select`` controls the ``ruff check --fix`` step that runs
        before ``ruff format``:
          - ``""``  → check with the project's configured rule set (used for
            equality comparison, where matching ``make fix`` exactly matters).
          - a value like ``"I"`` → check with only those rules (used before a
            merge, where we must NOT delete code — isort never removes).
          - ``None`` → skip check entirely, format only.

        The temp file lives in the project so ruff discovers the project's
        ``[tool.ruff]`` config by walking up from the file's location.
        """
        return run_ruff_on_text(src, self.project_path, check_select, rel_path=rel_path)

    def _ruff_normalize(self, src: str, rel_path: str | None = None) -> str | None:
        """Return ``src`` run through the project's full ruff (check --fix + format).

        Used to compare two snippets for *semantic* equality (applying the
        same transformation to both sides cancels formatting-only
        differences that ``make fix`` introduces but a user did not), and by
        :meth:`_write_rendered` to format template renders before writing.
        The destructive rules (unused-import removal) are safe in both
        cases: comparison results stay off disk, and written content is
        always a template default, never user code.
        """
        return self._run_ruff(src, "", rel_path)

    def _write_rendered(self, output_path: Path, content: str | bytes) -> None:
        """Write a rendered template file, formatted the way init formats it.

        Init runs the project's ruff (check --fix + format) over every
        generated file; writing a raw render here would leave add/remove
        output drifting from init output by formatting alone — e.g. an
        unused import that init stripped reappearing on every regen.
        Rendered content is the template default, never user code, so the
        destructive fix rules are safe. Falls back to the raw render when
        ruff is unavailable or fails. Bytes go in as they are.
        """
        if isinstance(content, bytes):
            output_path.write_bytes(content)
            return
        if output_path.suffix == ".py":
            # Normalize under the file's real project-relative path so the
            # project's per-file-ignores stay in force (issue #814: a temp
            # name let ruff strip deps.py's intentional re-exports).
            rel = str(output_path.relative_to(self.project_path))
            formatted = self._ruff_normalize(content, rel_path=rel)
            if formatted is not None:
                content = formatted
        output_path.write_text(content)

    @staticmethod
    def _spec_for(component: str) -> "PluginSpec | None":
        """The registry spec for a component or service name, if known.

        Imported lazily — ``components``/``services`` import from this
        module's neighbours, so a top-level import would close a cycle.
        Returns None for names in neither registry (third-party plugins,
        which carry their spec through the ``add_plugin`` path instead).
        """
        from .components import COMPONENTS
        from .services import SERVICES

        return COMPONENTS.get(component) or SERVICES.get(component)

    def _apply_removal_answer_resets(
        self, component: str, updated_answers: dict[str, Any]
    ) -> dict[str, Any]:
        """Revert ``component``'s spec-declared answer keys on removal.

        See :attr:`PluginSpec.reset_answers_on_remove`. Returns the
        answers dict with the resets applied; a no-op (same content) for
        specs that declare none, which is most of them.
        """
        spec = self._spec_for(component)
        if spec is None or not spec.reset_answers_on_remove:
            return updated_answers
        return {**updated_answers, **spec.reset_answers_on_remove}

    def _run_post_render_hook(
        self, component: str, updated_answers: dict[str, Any]
    ) -> None:
        """Invoke ``component``'s spec-declared post-render transform, if any.

        The add-path half of :attr:`PluginSpec.post_render`; init calls the
        same hooks from ``post_gen_tasks.cleanup_components``, so both
        paths produce identical trees. Unknown component names (and specs
        without a hook — the overwhelming majority) are a silent no-op.
        """
        spec = self._spec_for(component)
        if spec is None or spec.post_render is None:
            return
        verbose_print(f"   Running post-render transform for: {component}")
        spec.post_render(self.project_path, updated_answers)

    def _belongs_in_project(self, rel_path: str, installed: set[str]) -> bool:
        """Whether a spec-owned file is the cross-spec regen's to render.

        On disk, yes. Absent, only when an installed spec owns it and it
        rendered empty before this operation: its own gate is what turns
        on (finance's analyst endpoints when a persisted AI arrives). A file
        that rendered and is gone was deleted, and stays that way.
        """
        if (self.project_path / rel_path).exists():
            return True
        return rel_path in installed and not self._renders(rel_path, self.answers)

    def _regenerate_shared_files(
        self,
        updated_answers: dict[str, Any],
        operated: str | None = None,
        *,
        include_operated: bool = False,
        written: set[str] | None = None,
    ) -> tuple[list[str], list[str], list[str]]:
        """
        Regenerate shared template files with updated answers.

        Delegates to the render-diff engine (aegis-stack#916/#917),
        scoped to :attr:`_shared_scope` — every template path no
        component/service manifest claims, plus one documented exception
        (``get_shared_scope``, aegis-stack#918). The engine discovers
        which files this operation must touch by rendering
        ``self.answers`` (before) against ``updated_answers`` (after) and
        diffing, rather than from a hand-maintained file list — see
        ``aegis.core.render_diff`` for the full decision table.

        Other specs' owned files that are on disk join the scope too
        (``get_cross_spec_scope``): a file finance owns but that branches on
        ``include_auth`` is re-rendered when auth is added (#1217).

        Args:
            updated_answers: Updated Copier answers with component changes
            operated: The spec being added or removed; its own files are
                copied or deleted by the caller, not re-rendered here.
                ``None`` leaves other specs' files out of scope.
            include_operated: Re-render ``operated``'s own files too (an
                option upgrade of an installed spec).
            written: Paths the caller just wrote from the new answers;
                there is nothing to merge into them.

        Returns:
            Tuple of (updated_files, backed_up_files, need_manual_merge_files)
        """
        print(f"\n{t('updater.updating_shared')}")

        env_path = self.project_path / ".env.example"
        old_env_vars = (
            self._extract_env_vars(env_path.read_text()) if env_path.exists() else {}
        )

        scope = list(self._shared_scope)
        if operated is not None:
            fresh = written or set()
            installed = get_installed_owned_paths(updated_answers)
            scope += get_cross_spec_scope(
                self._aegis_template_paths,
                lambda rel: rel not in fresh
                and self._belongs_in_project(rel, installed),
                operated,
                include_operated=include_operated,
            )
            scope = sorted(set(scope))

        engine = self._render_diff_engine
        plans = engine.plan(self.answers, updated_answers, paths=scope)
        policy_by_path = {p.rel_path: p.policy for p in plans}
        result = engine.apply(plans)

        for rel_path in result.created:
            verbose_print(f"   Created: {rel_path}")
        for rel_path in result.overwritten:
            verbose_print(f"   Updated: {rel_path}")
        for rel_path in result.backed_up:
            verbose_print(f"   Backed up: {rel_path}")
        # Whole-file-gated shared files whose gate just turned off (e.g.
        # docker-compose.prod.yml when ingress is removed). Same verbosity
        # level as remove_component's own "Removed file:" lines.
        for rel_path in result.deleted:
            verbose_print(f"   Removed: {rel_path}")
        for rel_path in result.merged:
            print(f"   {t('updater.shared_merged', file=rel_path)}")
        for rel_path in result.conflicts:
            print(f"   {t('updater.shared_conflict', file=rel_path)}")

        # A USER_OWNED preserve is working as designed — the old
        # INTENTIONALLY_NOT_REGENERATED allowlist never surfaced those
        # files at all, since it wasn't even iterated by this method. Only
        # report a preserve as needing attention when the policy promised
        # regeneration and couldn't safely deliver it (diverged
        # WARN_IF_DIVERGED file, or a DEFAULT-policy merge that couldn't
        # run at all).
        reported_preserved = [
            rel_path
            for rel_path in result.preserved
            if policy_by_path.get(rel_path) is not FilePolicy.USER_OWNED
        ]
        for rel_path in reported_preserved:
            print(f"   {t('updater.shared_preserved', file=rel_path)}")

        # Show environment variable changes for .env.example, if it was
        # actually touched this call.
        if env_path.exists() and (
            ".env.example" in result.created
            or ".env.example" in result.overwritten
            or ".env.example" in result.merged
        ):
            new_env_vars = self._extract_env_vars(env_path.read_text())
            added_vars = {
                k: v for k, v in new_env_vars.items() if k not in old_env_vars
            }
            if added_vars:
                verbose_print("   New environment variables:")
                for var_name, var_value in sorted(added_vars.items()):
                    verbose_print(f"      • {var_name}={var_value}")

        shared_files_updated = result.created + result.overwritten + result.merged
        shared_files_backed_up = result.backed_up
        shared_files_need_manual_merge = result.conflicts + reported_preserved

        return (
            shared_files_updated,
            shared_files_backed_up,
            shared_files_need_manual_merge,
        )

    def _ensure_migration_skill(self, answers: dict[str, Any]) -> str | None:
        """Create the add-model-and-migration skill when migrations arrive.

        Init removes ``.claude/skills/add-model-and-migration`` alongside
        ``alembic/`` when nothing needs migrations, so a project that gains
        its first migration-bearing service via ``aegis add`` must get the
        skill back — the add-side mirror of that inline removal, like
        :meth:`_ensure_services_card` (issue #814).

        Only the add that brings the first migrations: a project that had
        them and lacks the skill predates it or removed it, and the skill
        comes with ``aegis update`` (aegis-stack#2029). ``self.answers`` is
        still the project's before this operation.

        Returns the project-relative path if it created the file, else None.
        """
        from .migration_generator import get_services_needing_migrations

        if get_services_needing_migrations(self.answers):
            return None
        if not get_services_needing_migrations(answers):
            return None
        output_path = self.project_path / MIGRATION_SKILL_FILE
        if output_path.exists():
            return None
        content = self._render_template_file(
            f"{PROJECT_SLUG_PLACEHOLDER}/{MIGRATION_SKILL_FILE}", answers
        )
        if content is None:
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(content)
        verbose_print(f"   Created cross-spec file: {MIGRATION_SKILL_FILE}")
        return MIGRATION_SKILL_FILE

    def _ensure_services_card(self, answers: dict[str, Any]) -> str | None:
        """Create ``services_card.py`` when an add brings the first service.

        ``ServicesCard`` is rendered at init and removed by post-gen cleanup
        when zero services are selected. The first service — or the first
        plugin, which the dashboard treats the same way — flips that
        condition back on, and the shared ``cards/__init__.py`` regenerates
        to import ``ServicesCard``, so the module must exist or the frontend
        import chain breaks (``ModuleNotFoundError`` on boot). The removal
        direction lives in ``post_gen_tasks.cleanup_components``; this is its
        add-side mirror, called from both ``add_component`` and ``add_plugin``.

        Returns the project-relative path if it created the file, else None.
        """
        if not shows_services_card(answers):
            return None
        output_path = self.project_path / SERVICES_CARD_FILE
        if output_path.exists():
            return None
        content = self._render_template_file(
            f"{PROJECT_SLUG_PLACEHOLDER}/{SERVICES_CARD_FILE}", answers
        )
        if content is None:
            return None
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._write_rendered(output_path, content)
        verbose_print(f"   Created cross-spec file: {SERVICES_CARD_FILE}")
        return SERVICES_CARD_FILE

    def _retire_services_card(self, answers: dict[str, Any]) -> str | None:
        """Delete ``services_card.py`` when a removal takes the last service
        or plugin: the remove-side mirror of :meth:`_ensure_services_card`,
        as init's cleanup does (aegis-stack#1424).

        Returns the project-relative path if it deleted the file, else None.
        """
        card = self.project_path / SERVICES_CARD_FILE
        if shows_services_card(answers) or not card.exists():
            return None
        apply_cleanup_path(self.project_path, SERVICES_CARD_FILE)
        verbose_print(f"   Removed file: {SERVICES_CARD_FILE}")
        return SERVICES_CARD_FILE

    def _merge_queryspy_baseline(
        self, answers: dict[str, Any], written: list[str]
    ) -> bool:
        """Add the template baseline's entries for ``written`` files to the
        project's ``.queryspy-baseline.json``.

        The project's entries stay as they are; the result keeps queryspy's
        own order. A project without a baseline (no database) is left alone.
        Returns whether the file changed.
        """
        path = self.project_path / QUERYSPY_BASELINE_FILE
        rendered = self._render_template_file(
            f"{PROJECT_SLUG_PLACEHOLDER}/{QUERYSPY_BASELINE_FILE}", answers
        )
        if not path.exists() or rendered is None:
            return False
        doc = json.loads(path.read_text())
        entries = doc.get("entries", [])
        kept = {f for f in written if (self.project_path / f).is_file()}
        added = [
            e
            for e in json.loads(rendered)["entries"]
            if e.get("file") in kept and e not in entries
        ]
        if not added:
            return False
        doc["entries"] = sorted(
            [*entries, *added],
            key=lambda e: tuple(e.get(k) or "" for k in _QUERYSPY_ENTRY_ORDER),
        )
        path.write_text(json.dumps(doc, indent=2) + "\n")
        verbose_print(f"   Merged {len(added)} queryspy baseline entries")
        return True

    def _renders(self, rel_path: str, answers: dict[str, Any]) -> bool:
        """Whether ``rel_path``'s template renders anything for ``answers``."""
        content = self._template_content(
            f"{PROJECT_SLUG_PLACEHOLDER}/{rel_path}", answers
        )
        return bool(content and content.strip())

    def _template_content(
        self, template_file: str, answers: dict[str, Any]
    ) -> str | bytes | None:
        """What ``template_file`` writes: its render, or the bytes of an image
        or font, which nothing renders."""
        if not is_binary_asset(template_file):
            return self._render_template_file(template_file, answers)
        raw_path = self.template_path / template_file
        return raw_path.read_bytes() if raw_path.is_file() else None

    def _render_template_file(
        self, template_file: str, context: dict[str, Any]
    ) -> str | None:
        """
        Render a Jinja2 template file.

        Args:
            template_file: Template file path (relative to template root)
            context: Jinja2 context variables

        Returns:
            Rendered content, or None if template not found
        """
        # Render .jinja templates through Jinja2.
        try:
            template = self.jinja_env.get_template(f"{template_file}{JINJA_EXTENSION}")
            return template.render(context)
        except TemplateNotFound:
            pass

        # Non-.jinja files are copied verbatim — same contract Copier uses.
        # Rendering them through Jinja2 breaks any source that legitimately
        # contains brace syntax (Python f-string {{...}} escapes, Alpine/HTMX
        # attributes, CSS in inline strings, etc.).
        raw_path = self.template_path / template_file
        if raw_path.is_file():
            return raw_path.read_text()
        return None

    def install_plugin_template_tree(
        self, plugin_module_name: str, *, backup_label: str | None = None
    ) -> list[str]:
        """Render the plugin's template tree into the project.

        Thin wrapper over :meth:`render_plugin_tree` preserving the
        original ``list[str]`` contract; see there for the semantics.
        """
        return self.render_plugin_tree(
            plugin_module_name, backup_label=backup_label
        ).written

    def render_plugin_tree(
        self,
        plugin_module_name: str,
        *,
        backup_label: str | None = None,
        extras: dict[str, list[str]] | None = None,
    ) -> PluginRenderResult:
        """Render the plugin's template tree into the project.

        Plugins ship a ``<package>/templates/{{ project_slug }}/...``
        directory parallel to aegis-stack's own. This method locates
        that tree via :func:`aegis.core.plugins.template_resolver.get_plugin_template_root`,
        renders every ``*.jinja`` file through a fresh Jinja2 environment
        rooted at the plugin's templates dir (so ``include`` / ``extends``
        resolve against the plugin's tree, not aegis-stack's), and writes
        the rendered output at the corresponding relative path under
        ``self.project_path``.

        The render context is the project's current ``self.answers``,
        so plugin templates can branch on the same project state that
        aegis-stack templates do (``include_database``, ``database_engine``,
        etc.).

        **Existing files are overwritten — deliberately.** A plugin's
        files are vendored artifacts owned by that plugin, not scaffolding
        the project takes ownership of; an upgrade re-renders them
        wholesale, the way ``npm update`` replaces a package rather than
        merging your edits into it. Editing them is allowed, but an
        upgrade replaces them. (A true 3-way merge isn't even available
        here: pip has already swapped the plugin package by upgrade time,
        so the previous version's templates — the merge base — no longer
        exist on disk.)

        What it does NOT do is destroy work *silently*. Plugin files land
        in the user's own repo next to their code, where "this is
        vendored" isn't self-evident, so any existing file whose content
        differs from the incoming render is first snapshotted under
        ``.aegis/plugin-backups/<backup_label>/`` (``.aegis/`` is already
        gitignored in generated projects) and reported in
        :attr:`PluginRenderResult.replaced`. Unchanged files are not
        backed up, so a routine no-op re-render leaves no litter.

        ``backup_label`` names the snapshot directory — callers pass the
        version being replaced (e.g. ``"scraper/1.2.0"``). Defaults to
        ``"previous"`` when the caller doesn't know it.

        ``extras`` is the plugin's ``FileManifest.extras``: a group whose
        answer key is off is not written, as an in-tree spec's is not
        (its Overseer page without ``include_htmx``). Re-rendering after
        that answer turns on brings it.

        **Filesystem-only.** Uses ``Path.rglob`` and ``FileSystemLoader``
        on the resolver's returned path, which requires a real on-disk
        directory. Zipped wheels are not supported today — see
        ``aegis.core.plugins.template_resolver`` for the rationale.
        """
        tree = plugin_tree_files(plugin_module_name)
        if tree is None:
            return PluginRenderResult()
        template_root, files = tree
        off = [
            Path(path)
            for key, paths in (extras or {}).items()
            if not group_on(key, self.answers)
            for path in paths
        ]
        files = [f for f in files if not any(f[1].is_relative_to(path) for path in off)]

        plugin_env = build_template_env(template_root)
        backup_root = (
            self.project_path
            / PLUGIN_BACKUP_DIR
            / (backup_label or DEFAULT_PLUGIN_BACKUP_LABEL)
        )

        result = PluginRenderResult()
        # Everything the plugin ships, not only its templates. A plugin
        # vendors a tree: a seed fixture, a ``py.typed`` marker, an icon,
        # a ``.sql``. Walking ``*.jinja`` alone dropped those silently -
        # not written, not reported, no warning - and a plain
        # ``__init__.py`` that never landed left a namespace package that
        # imported fine and had no ``__file__``.
        for source_file, out_rel, is_template in files:
            out_path = self.project_path / out_rel

            out_path.parent.mkdir(parents=True, exist_ok=True)
            if is_template:
                # Jinja2 needs the template name relative to the loader's
                # root (template_root, not project_slug_dir) so it can
                # resolve includes against sibling files.
                template_name = str(source_file.relative_to(template_root))
                content = plugin_env.get_template(template_name).render(self.answers)
                if self._snapshot_if_replaced(out_path, content, backup_root):
                    result.replaced.append(str(out_rel))
                self._write_rendered(out_path, content)
            else:
                # Read as bytes: a vendored asset can be an image, and its
                # contents are data rather than a template - ``{{ ... }}``
                # in a JSON fixture stays exactly as the plugin wrote it.
                raw = source_file.read_bytes()
                if self._snapshot_if_replaced_bytes(out_path, raw, backup_root):
                    result.replaced.append(str(out_rel))
                out_path.write_bytes(raw)
            result.written.append(str(out_rel))

        return result

    def _snapshot_if_replaced(
        self, out_path: Path, incoming: str, backup_root: Path
    ) -> bool:
        """Copy ``out_path`` into ``backup_root`` if the write replaces it.

        "Replaces" means the file exists and its content differs from
        ``incoming`` — an identical re-render is a no-op worth no backup.
        Returns True when a snapshot was taken.

        Comparison is exact rather than whitespace/ruff-normalized: the
        point is "did the bytes on disk change", not "did the author's
        intent change", and an unreadable (binary/non-UTF-8) file is
        snapshotted rather than skipped, since losing it would be the
        worse failure.
        """
        if not out_path.exists():
            return False
        try:
            if out_path.read_text() == incoming:
                return False
        except (OSError, UnicodeDecodeError):
            pass  # unreadable as text — snapshot it rather than risk loss

        backup_path = backup_root / out_path.relative_to(self.project_path)
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, backup_path)
        return True

    def _rerender_installed_plugins(self, answers: dict[str, Any]) -> list[str]:
        """Re-render every installed plugin's tree against current answers.

        A plugin's files are vendored artifacts it owns and an upgrade
        replaces them wholesale, so re-rendering is the defined behaviour
        rather than a risk - and it is the only way a component added
        after the plugin reaches the plugin's render-time gates. Local
        edits are snapshotted first, exactly as on an upgrade.
        """
        from .plugins.composer import PLUGINS_ANSWER_KEY
        from .plugins.discovery import discover_plugins, module_name_for

        specs = {spec.name: spec for spec in discover_plugins()}
        rerendered: list[str] = []
        previous_answers = self.answers
        self.answers = answers
        try:
            for entry in answers.get(PLUGINS_ANSWER_KEY) or []:
                name = entry.get("name") if isinstance(entry, dict) else None
                if not name:
                    continue
                module = module_name_for(name)
                if module is None:
                    # Recorded in answers but not importable here: the
                    # package is gone or this is another machine. Nothing
                    # to render, and not this command's problem to report.
                    continue
                spec = specs.get(name)
                if self.render_plugin_tree(
                    module,
                    backup_label=name,
                    extras=spec.files.extras if spec else None,
                ).written:
                    rerendered.append(name)
        finally:
            self.answers = previous_answers
        return rerendered

    def _specs_left_behind(
        self, component: str, unmerged: list[str], answers: dict[str, Any]
    ) -> list[str]:
        """Installed specs owning a file the add could not bring up to date.

        ``unmerged`` is what the shared regen left on its old render: a
        conflict, or an edited file it preserved. A spec whose files all
        re-rendered is current, whatever its templates mention.
        """
        from .components import COMPONENTS
        from .services import SERVICES

        stale = set(unmerged)
        return sorted(
            name
            for name in {**SERVICES, **COMPONENTS}
            if name != component
            and answers.get(AnswerKeys.include_key(name))
            and stale & set(get_component_files(name, full=True, answers=answers))
        )

    def _snapshot_if_replaced_bytes(
        self, out_path: Path, incoming: bytes, backup_root: Path
    ) -> bool:
        """``_snapshot_if_replaced`` for a vendored asset.

        Same rule, compared as bytes: a plugin's fixtures and images are
        not text, and an identical re-copy is still worth no backup.
        """
        if not out_path.exists():
            return False
        try:
            if out_path.read_bytes() == incoming:
                return False
        except OSError:
            pass  # unreadable — snapshot it rather than risk loss

        backup_path = backup_root / out_path.relative_to(self.project_path)
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(out_path, backup_path)
        return True

    def remove_plugin(
        self, spec: Any, plugin_module_name: str | None = None
    ) -> UpdateResult:
        """Uninstall a plugin from the project.

        Mirror of :meth:`add_plugin`:

        1. Drop the plugin's ``_plugins[i]`` entry from answers and
           persist.
        2. Regenerate shared template files so the plugin's wiring no
           longer appears in routes / cards / modals / etc.
        3. Apply :class:`FileManifest` cleanup to remove the plugin's
           own files from the project tree, then delete whatever else its
           template tree rendered (``plugin_module_name`` locates it).
        4. Run post-generation tasks (``uv sync`` to drop deps).

        Its revisions stay; one more exports its tables and drops them
        (``generate_drop_revision``), so the revisions rebuild the models and
        a re-add restores the rows. ``aegis remove-service`` writes the same
        revision.

        Returns an :class:`UpdateResult`. ``success=False`` with a
        clear error message if the plugin isn't currently installed.
        """
        from .file_manifest import iter_cleanup_paths
        from .migration_generator import _pin_alembic

        files_deleted: list[str] = []
        try:
            # Normalise legacy entries — pre-Round-8 ``_plugins`` data
            # could be a list of strings (``"plugin>=1.0"``); only
            # dict-shaped entries carry a ``name`` field. Filter to the
            # safe shape before reading / rewriting.
            raw_plugins = self.answers.get(PLUGINS_ANSWER_KEY) or []
            existing_plugins: list[dict[str, Any]] = [
                p for p in raw_plugins if isinstance(p, dict)
            ]
            if not any(p.get("name") == spec.name for p in existing_plugins):
                raise ValueError(
                    f"Plugin {spec.name!r} is not installed in this project"
                )

            updated_plugins = [
                p for p in existing_plugins if p.get("name") != spec.name
            ]
            updated_answers = {**self.answers, PLUGINS_ANSWER_KEY: updated_plugins}

            # Shared file regen — the plugin is no longer in ``_plugins``, so
            # its wiring loops emit nothing for it. This runs BEFORE the
            # answers are persisted: ``_save_answers`` reassigns
            # ``self.answers``, which is what the render-diff engine renders
            # its BASE (pristine baseline) from, so saving first makes every
            # file needing regeneration look hand-edited and it gets skipped.
            # Same bug as remove_component's. See #869.
            env_before = self._example_keys()
            (
                shared_updated,
                shared_backed_up,
                shared_manual_merge,
            ) = self._regenerate_shared_files(updated_answers, spec.name)
            self._retire_env_keys(env_before, spec.name)

            # Persist. If the disk cleanup below fails, the answers still
            # reflect reality and a re-run picks up where we left off.
            self._save_answers(updated_answers)

            # Plugin's own files. ``FileManifest.iter_cleanup_paths``
            # with ``selected=False`` walks the manifest as if the
            # plugin were never selected, yielding everything to
            # delete.
            for rel_path in [
                *iter_cleanup_paths(spec, selected=False),
                *self._plugin_tree_paths(plugin_module_name),
            ]:
                if not (self.project_path / rel_path).exists():
                    continue
                apply_cleanup_path(self.project_path, rel_path)
                files_deleted.append(rel_path)
            if card := self._retire_services_card(updated_answers):
                files_deleted.append(card)
            # The plugin's revisions stay, so history stays consistent: one
            # more revision exports its tables and drops them, and a re-add
            # restores from that export. The regen above drops alembic once
            # no answer needs it; these revisions still do.
            held = None
            if (self.project_path / "alembic").is_dir():
                _pin_alembic(self.project_path)
                held = self._drop(spec.name)

            self.run_post_generation_tasks()

            return UpdateResult(
                component=spec.name,
                files_deleted=files_deleted,
                shared_files_updated=shared_updated,
                shared_files_backed_up=shared_backed_up,
                shared_files_need_manual_merge=shared_manual_merge,
                success=True,
                held=held,
            )
        except Exception as e:
            return UpdateResult(
                component=spec.name,
                files_deleted=files_deleted,
                success=False,
                error_message=str(e),
            )

    @cached_property
    def _paths_at_project_commit(self) -> set[str] | None:
        """Project paths the template had at the project's recorded commit.

        Read from this CLI's template when it is a git checkout holding the
        commit, else from the remote ``aegis update`` resolves against (an
        installed wheel). ``None`` when neither can: no commit recorded,
        offline, or a commit the remote does not have.
        """
        from .post_gen_tasks import with_rendered_names

        commit = get_current_template_commit(self.project_path)
        if commit is None:
            return None
        try:
            listing: Iterable[str] = subprocess.run(
                ["git", *template_tree_args(commit)],
                cwd=self.template_path,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.split("\0")
        except (OSError, subprocess.CalledProcessError):
            repo_url = template_repo_url(self.answers)
            try:
                listing = template_tree_at_remote(commit, repo_url)
            except (OSError, subprocess.SubprocessError) as e:
                logger.warning(
                    "Template at %s not readable from %s (%s): a missing "
                    "component file counts as deleted",
                    commit[:8],
                    repo_url,
                    e,
                )
                return None
        paths = {path for p in listing if (path := project_path_for(p))}
        return with_rendered_names(paths)

    def _predates(self, rel_path: str) -> bool:
        """True when the project's template version never had ``rel_path``,
        so its absence is not the project's deletion."""
        had = self._paths_at_project_commit
        return had is not None and rel_path not in had

    @cached_property
    def _aegis_template_paths(self) -> frozenset[str]:
        """Every path aegis's own templates can produce. Cached: the walk
        covers thousands of files and the tree never changes mid-update."""
        return frozenset(self._render_diff_engine.discover_paths())

    def _plugin_tree_paths(self, plugin_module_name: str | None) -> list[str]:
        """Every path the plugin's tree renders that aegis's own templates don't.

        ``add`` renders the whole tree, but the manifest is hand-kept: a
        file it forgets (crawl4ai's tests) would outlive the remove and
        import modules just deleted. A path aegis's own templates also
        produce is shared, and stays.
        """
        if plugin_module_name is None:
            return []
        tree = plugin_tree_files(plugin_module_name)
        if tree is None:
            return []
        shared = self._aegis_template_paths
        return [str(out) for _, out, _ in tree[1] if str(out) not in shared]

    def add_plugin(
        self,
        spec: Any,
        plugin_module_name: str,
        plugin_options: dict[str, Any] | None = None,
        *,
        run_post_gen: bool = True,
    ) -> UpdateResult:
        """Install a plugin into the project.

        Higher-level than :meth:`install_plugin_template_tree` —
        this is the full ``aegis add <plugin>`` operation:

        1. Serialise the plugin spec into a ``_plugins[i]`` entry
           (predicates evaluated against the merged opts dict, see
           ``plugin_composer``).
        2. Append it to ``self.answers["_plugins"]`` and persist.
        3. Regenerate shared template files so the new plugin loops
           emit imports / wiring for this plugin.
        4. Drop the plugin's own template tree into the project.
        5. Run post-generation tasks (``uv sync`` + format), unless the
           caller asked to defer them via ``run_post_gen=False``.

        Returns an :class:`UpdateResult` describing the surface area
        that changed. Existing plugin entries with the same name are
        replaced (idempotent).

        ``run_post_gen=False`` is used by the resolver flow in
        ``aegis add`` — it batches multiple component / service /
        plugin installs and runs ``uv sync`` + ``make fix`` exactly
        once at the end (avoids the N+1 sync that nesting would
        otherwise produce).
        """
        from .plugins.composer import serialize_plugin_to_answer

        files_modified: list[str] = []
        try:
            # Normalise legacy entries — see ``remove_plugin`` for the
            # full rationale. Same filter; same intent.
            raw_plugins = self.answers.get(PLUGINS_ANSWER_KEY) or []
            existing_plugins: list[dict[str, Any]] = [
                p for p in raw_plugins if isinstance(p, dict)
            ]
            # The version being replaced, captured before the entry is
            # dropped below — names the backup dir for any plugin file
            # this install overwrites.
            previous_entry = next(
                (p for p in existing_plugins if p.get("name") == spec.name), None
            )
            previous_version = (previous_entry or {}).get("version")
            # Idempotent: same plugin name replaces an existing entry
            # rather than duplicating. Plugin authors who want re-add
            # semantics use ``aegis remove`` + ``aegis add`` explicitly.
            existing_plugins = [
                p for p in existing_plugins if p.get("name") != spec.name
            ]

            entry = serialize_plugin_to_answer(
                spec,
                plugin_options=plugin_options,
                project_answers=self.answers,
            )
            existing_plugins.append(entry)

            updated_answers = {**self.answers, PLUGINS_ANSWER_KEY: existing_plugins}

            # Shared file regen BEFORE persisting, the same order
            # ``remove_plugin`` and ``remove_component`` use. Regen renders
            # its BASE from ``self.answers`` and its OURS from
            # ``updated_answers``; ``_save_answers`` rebinds
            # ``self.answers`` to the dict it is handed, so persisting
            # first makes both sides the same object — every file compares
            # equal to itself, nothing is classified as changed, and the
            # plugin's ``{% for p in _plugins %}`` wiring never reaches
            # the project. Same bug class as #869. See
            # ``tests/cli/test_add_plugin_shared_regen.py``.
            (
                shared_updated,
                shared_backed_up,
                shared_manual_merge,
            ) = self._regenerate_shared_files(updated_answers, spec.name)
            files_modified.extend(shared_updated)

            # Persist once regen has its pre-operation baseline. Still
            # before this method returns, so the resolver flow's next
            # ManualUpdater reads the plugin back from disk.
            self._save_answers(updated_answers)

            # Plugin's own template tree — renders with ``self.answers``,
            # which now includes this plugin. Vendored semantics: existing
            # files are replaced, but anything whose content differed is
            # snapshotted under the version it's replacing and reported.
            backup_label = (
                f"{_safe_path_segment(spec.name)}/"
                f"{_safe_path_segment(str(previous_version))}"
                if previous_version
                else DEFAULT_PLUGIN_BACKUP_LABEL
            )
            plugin_render = self.render_plugin_tree(
                plugin_module_name,
                backup_label=backup_label,
                extras=spec.files.extras,
            )
            files_modified.extend(plugin_render.written)
            if plugin_render.replaced:
                brand.warn(
                    t(
                        "plugins.local_changes_replaced",
                        count=len(plugin_render.replaced),
                        name=spec.name,
                        path=f"{PLUGIN_BACKUP_DIR / backup_label}",
                    )
                )

            # Cross-spec: the shared cards/__init__.py imports ServicesCard
            # once any plugin is present, so make sure the module exists.
            created_card = self._ensure_services_card(updated_answers)
            if created_card:
                files_modified.append(created_card)

            # Migration tail, the same one ``add_service`` gives in-tree
            # services: a plugin that declares tables needs alembic
            # bootstrapped, its revisions written, and applied. Without
            # it the router mounts over tables nobody created.
            # ``run_migrations`` failure is non-fatal, as in ``add_service``.
            held = None
            if getattr(spec, "migrations", None):
                held = self.write_schema_or_hold([], plugins=[spec])
            if held:
                return UpdateResult(
                    component=spec.name,
                    files_modified=files_modified,
                    shared_files_need_manual_merge=shared_manual_merge,
                    success=True,
                    held=held,
                )

            # Post-gen — uv sync picks up the plugin's pyproject deps,
            # make fix re-formats anything we touched. Skipped when the
            # caller (resolver flow) is batching installs and will run
            # post-gen once at the end.
            if run_post_gen:
                self.run_post_generation_tasks()

            return UpdateResult(
                component=spec.name,
                files_modified=files_modified,
                shared_files_updated=shared_updated,
                shared_files_backed_up=shared_backed_up,
                shared_files_need_manual_merge=shared_manual_merge,
                success=True,
            )
        except Exception as e:
            return UpdateResult(
                component=spec.name,
                files_modified=files_modified,
                success=False,
                error_message=str(e),
            )

    def _is_variant_upgrade(
        self, component: str, additional_data: dict[str, Any] | None
    ) -> bool:
        """An already-enabled service asked for a variant above its current one.

        The spec's options say which answers hold its variant
        (``auth_level``, ``ai_framework``). ``answers_delta`` applies the
        one rule every caller shares: at or below the current level is
        satisfied (so a downgrade never rewrites a level), above it is an
        upgrade, an unordered mismatch is a conflict. ``add-service
        auth[org]`` on basic auth and the resolver installing a plugin
        that requires ``auth[org]`` both land here.
        """
        if (
            not additional_data
            or self.answers.get(AnswerKeys.include_key(component)) is not True
        ):
            return False
        from .option_spec import answers_delta, variant_answer_keys

        spec = self._spec_for(component)
        if spec is None:
            return False
        requested = {
            key: additional_data[key]
            for key in variant_answer_keys(spec)
            if key in additional_data
        }
        return bool(answers_delta(spec, requested, self.answers, deliberate=True))

    def _save_answers(self, answers: dict[str, Any]) -> None:
        """
        Save updated answers to .copier-answers.yml.

        Args:
            answers: Updated answers dictionary
        """
        import yaml

        answers_file = self.project_path / AnswerKeys.ANSWERS_FILENAME

        # Preserve metadata
        answers_with_meta = {
            **answers,
            "_commit": answers.get("_commit", "None"),
            "_src_path": answers.get("_src_path", str(self.template_path)),
        }

        with open(answers_file, "w") as f:
            f.write(COPIER_ANSWERS_HEADER)
            yaml.safe_dump(
                answers_with_meta, f, default_flow_style=False, sort_keys=False
            )

        self.answers = answers

    def reconcile_answers_from_disk(self) -> dict[str, Any]:
        """Infer ``include_*`` / ``auth_level`` flags from filesystem markers.

        Some legacy projects have a ``.copier-answers.yml`` that is
        missing flags for services that are actually installed on disk
        (we've seen this with ``include_insights`` and its sub-flags).
        When that happens, ``_regenerate_shared_files`` renders shared
        templates with the wrong gating and drops env-bound Settings
        fields, which causes Pydantic ``extra_forbidden`` crashes on
        boot. See issue #686 — Failure B.

        Starts from :func:`detect_existing_features`, what ``aegis update``
        reads off the project, and adds the legacy markers it lacks
        (database, observability, ingress, auth level, OAuth). The result
        carries what the project states either way (an insights source it
        does not register, a finance provider set ``False``, ``ollama_mode``)
        and otherwise only flags to set ``True``: file presence is a strong
        "installed" signal, absence is not a reliable "not installed" one.
        The caller fills only what the answers file never answered.
        """
        proj = self.project_path
        inferred: dict[str, Any] = detect_existing_features(proj)

        def has_file(*relative: str) -> bool:
            full = proj
            for part in relative:
                full = full / part
            return full.is_file()

        def has_nonstub_dir(*relative: str) -> bool:
            full = proj
            for part in relative:
                full = full / part
            if not full.is_dir():
                return False
            for child in full.rglob("*.py"):
                if child.name == "__init__.py":
                    continue
                try:
                    if child.read_text().strip():
                        return True
                except (OSError, UnicodeDecodeError):
                    continue
            return False

        def auth_module(*candidates: str) -> Path | None:
            """The auth module at its current path, else at the paths it had
            before (the domains move, the auth restructure), so an older
            project still infers."""
            for candidate in candidates:
                path = proj / "app" / "services" / "auth" / candidate
                if path.is_file():
                    return path
            return None

        # Components whose legacy marker differs from the spec's.
        if (proj / "alembic").is_dir() or has_nonstub_dir("app", "models"):
            inferred[AnswerKeys.DATABASE] = True
        if has_nonstub_dir("app", "components", "backend", "observability"):
            inferred[AnswerKeys.OBSERVABILITY] = True
        if has_nonstub_dir("app", "components", "backend", "ingress"):
            inferred[AnswerKeys.INGRESS] = True

        # Auth level — only meaningful if auth itself is installed.
        # RBAC is gated by inline ``{% if include_auth_rbac %}`` blocks
        # in existing files rather than a dedicated module, so we sniff
        # ``def require_role`` in the rendered auth service module — that
        # symbol is only emitted when RBAC is on. Org is detected via
        # the orgs domain (whole-file gated).
        if inferred.get(AnswerKeys.AUTH) or self.answers.get(AnswerKeys.AUTH):
            auth_svc = auth_module("service.py", "auth_service.py")
            has_require_role = False
            if auth_svc is not None:
                try:
                    has_require_role = "def require_role" in auth_svc.read_text()
                except (OSError, UnicodeDecodeError):
                    has_require_role = False
            orgs = auth_module(
                "domains/orgs/organizations.py", "orgs.py", "org_service.py"
            )
            if orgs is not None:
                inferred.update(_true_flags(auth_level_answers(AuthLevels.ORG)))
            elif has_require_role:
                inferred.update(_true_flags(auth_level_answers(AuthLevels.RBAC)))

        # Auth OAuth / guest markers: each router exists as a non-stub when
        # its flag was wired
        for name, key in (
            ("oauth.py", AnswerKeys.AUTH_OAUTH),
            ("guest.py", AnswerKeys.AUTH_GUEST),
        ):
            if not has_file("app", "components", "backend", "api", "auth", name):
                continue
            path = proj / "app" / "components" / "backend" / "api" / "auth" / name
            try:
                if path.read_text().strip():
                    inferred[key] = True
            except (OSError, UnicodeDecodeError):
                pass

        return inferred

    def run_post_generation_tasks(self) -> None:
        """
        Run post-generation tasks (uv sync, make fix).

        Public so callers that batch multiple ``add_*`` operations
        (e.g. the plugin resolver flow in ``aegis add``) can defer
        sync/format with ``run_post_gen=False`` per call and invoke
        this exactly once at the end of the whole operation.

        This ensures:
        - Dependencies are updated
        - Code is auto-formatted
        - Imports are organized
        """
        from .catalog_docs import fill_readme

        fill_readme(self.project_path)
        print(f"\n{t('updater.running_postgen')}")

        # The secrets component encrypts with ENCRYPTION_KEY and has no
        # fallback, so a project that has it gets one if .env lacks it.
        if self.answers.get(AnswerKeys.SECRETS) is True:
            from .post_gen_tasks import ensure_encryption_key

            if ensure_encryption_key(self.project_path):
                print(f"   {t('postgen.encryption_key_created')}")

        # Run uv sync to update dependencies
        try:
            subprocess.run(
                ["uv", "sync"],
                cwd=self.project_path,
                check=True,
                capture_output=True,
            )
            print(f"   {t('updater.deps_synced')}")
        except subprocess.CalledProcessError as e:
            print(f"   Warning: Failed to sync dependencies: {e}")

        # Format what this run wrote, never the rest of the project: a
        # project may keep files unformatted on purpose, and ``make fix``
        # (``ruff format .``) rewrote them on every add.
        changed = _changed_files(self.project_path)
        if changed is None:
            formatted = (
                subprocess.run(
                    ["make", "fix"], cwd=self.project_path, capture_output=True
                ).returncode
                == 0
            )
        else:
            formatted = ruff_fix_files(self.project_path, changed)
        if formatted:
            print(f"   {t('updater.code_formatted')}")
        else:
            typer.echo(
                "   "
                + brand.warn_text("Warning:")
                + " "
                + brand.accent_text("make fix")
                + " had issues. Run it manually to see details."
            )


def _changed_files(project_path: Path) -> list[str] | None:
    """Files changed since the last commit, modified or new; ``None`` when
    the project is not a git repository (nothing says what changed).

    The add commands start from a clean tree, so these are what the
    operation wrote.
    """
    try:
        listed = subprocess.run(
            ["git", "ls-files", "--modified", "--others", "--exclude-standard"],
            cwd=project_path,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    paths = sorted(set(listed.stdout.splitlines()))
    return [p for p in paths if (project_path / p).is_file()]


def add_component_manual(
    project_path: Path,
    component: str,
    additional_data: dict[str, Any] | None = None,
) -> None:
    """
    Convenience function to add a component to a project.

    Args:
        project_path: Path to the Aegis Stack project
        component: Component name
        additional_data: Additional configuration data
    """
    updater = ManualUpdater(project_path)
    updater.add_component(component, additional_data)


def remove_component_manual(project_path: Path, component: str) -> None:
    """
    Convenience function to remove a component from a project.

    Args:
        project_path: Path to the Aegis Stack project
        component: Component name
    """
    updater = ManualUpdater(project_path)
    updater.remove_component(component)


def _union(held: list[str] | None, more: list[str] | None) -> list[str]:
    """``held`` with ``more`` after it, each name once."""
    return list(dict.fromkeys([*(held or []), *(more or [])]))
