"""
Copier template engine integration.

This module provides Copier template generation functionality alongside
the existing Cookiecutter engine. It's designed to maintain feature parity
during the migration period.
"""

import subprocess
from pathlib import Path
from typing import Any

import typer
import yaml
from copier import run_copy

from aegis import __version__
from aegis.i18n import t

from ..cli import brand
from ..config.defaults import (
    DEFAULT_PYTHON_VERSION,
    GITHUB_TEMPLATE_URL,
    version_to_git_tag,
)
from ..constants import (
    AIFrameworks,
    AIProviders,
    AnswerKeys,
    AuthLevels,
    InferenceEngines,
    InferencePlacement,
    InferenceSpeech,
    OllamaMode,
    PaymentProviders,
    PostgresProviders,
    StorageBackends,
    WorkerBackends,
)
from .build_reporter import BuildReporter
from .component_files import AI_PERSISTENCE, group_on
from .components import COMPONENTS, ComponentType
from .migration_generator import (
    get_services_needing_migrations,
)
from .post_gen_tasks import cleanup_components, run_post_generation_tasks
from .services import SERVICES
from .template_generator import TemplateGenerator
from .verbosity import is_verbose, verbose_print

# The identity ``aegis init`` commits the generated project as, set in the
# project's own git config so the first commit works on any machine.
AEGIS_GIT_NAME = "Aegis Stack"
AEGIS_GIT_EMAIL = "noreply@aegis-stack.dev"

# Recorded as ``aegis_version`` when the generating CLI did not say.
NO_AEGIS_VERSION = "0.0.0"


def ensure_commit_identity(project_path: Path) -> None:
    """Let init commit on a machine where git knows nobody (CI), without
    claiming the project for the bot where it knows its owner.

    Set in the project's own config it would author every later commit
    there, and ``aegis deploy`` would record the bot as the deployer.
    """
    known = subprocess.run(
        ["git", "config", "user.email"],
        cwd=project_path,
        capture_output=True,
        text=True,
    ).stdout.strip()
    if known:
        return
    for key, value in (("user.name", AEGIS_GIT_NAME), ("user.email", AEGIS_GIT_EMAIL)):
        subprocess.run(
            ["git", "config", key, value], cwd=project_path, capture_output=True
        )


def derive_include_flags(template_context: dict[str, Any]) -> dict[str, bool]:
    """One ``include_<name>`` Copier bool per optional component and service.

    The registries are the source of truth for which include flags exist, so
    a new spec flows into Copier data with no hand-written entry here. The
    context values are the generator's cookiecutter-era "yes"/"no" strings;
    a key absent from the context counts as "no".
    """
    names = [
        name for name, spec in COMPONENTS.items() if spec.type != ComponentType.CORE
    ]
    names.extend(SERVICES)
    return {
        AnswerKeys.include_key(name): template_context.get(
            AnswerKeys.include_key(name), "no"
        )
        == "yes"
        for name in names
    }


def is_git_repo(path: Path) -> bool:
    """
    Check if path is inside a git repository.

    Args:
        path: Path to check

    Returns:
        True if path has a .git directory (is a git repo root)
    """
    return (path / ".git").exists()


def _render_copier_project(
    copier_data: dict[str, Any],
    output_dir: Path,
    vcs_ref: str | None = None,
    skip_llm_sync: bool = False,
    dev_mode: bool = False,
    reporter: "BuildReporter | None" = None,
    template_path: str | None = None,
) -> Path:
    """Render a Copier project from prepared *copier_data* and run post-gen tasks."""
    import shutil
    import tempfile

    project_slug = str(copier_data["project_slug"])

    # Detect dev vs production mode for template sourcing
    # - Dev mode (--dev flag): Use plain file path to read from working tree
    # - Development: Use git+file:// URL to access local git repo at HEAD
    # - Production (pip/uvx install): Use GitHub URL (no local git repo)
    from .copier_updater import get_template_root, resolve_version_to_ref

    template_root = get_template_root(template_path)

    dev_template_dir: tempfile.TemporaryDirectory[str] | None = None

    if dev_mode:
        # Dev mode: read directly from working tree (uncommitted changes)
        # WARNING: Projects generated in dev mode cannot be updated with aegis update
        dev_template_dir = tempfile.TemporaryDirectory(prefix="aegis-template-dev-")
        dev_template_root = Path(dev_template_dir.name)
        shutil.copy2(template_root / "copier.yml", dev_template_root / "copier.yml")
        template_subdir = Path("aegis") / "templates" / "copier-aegis-project"
        shutil.copytree(
            template_root / template_subdir,
            dev_template_root / template_subdir,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"),
        )
        template_source = str(dev_template_root)
        resolved_ref = None  # No version pinning in dev mode
    elif is_git_repo(template_root):
        # Development mode: local git repository available
        # Always use git+file:// URL so projects are updatable
        template_source = f"git+file://{template_root}"
        if vcs_ref:
            # Specific version requested - resolve to git reference
            resolved_ref = resolve_version_to_ref(vcs_ref, template_root)
        else:
            # No version specified - use HEAD so project has valid _commit
            # This is CRITICAL for aegis update to work properly
            resolved_ref = "HEAD"
    else:
        # Production mode: installed via pip/uvx (no .git directory)
        # Use GitHub URL for template source with CLI version as default ref
        # This ensures CLI v0.4.1 uses template v0.4.1, not HEAD
        template_source = GITHUB_TEMPLATE_URL
        resolved_ref = vcs_ref if vcs_ref else version_to_git_tag(__version__)

    # Store template version in answers for future reference
    # This allows aegis update to show "v0.4.1" instead of commit hash
    if resolved_ref is None:
        # Dev mode - no version tracking
        template_version = "dev"
    elif resolved_ref.startswith("v"):
        # Version tag (e.g., "v0.4.1") -> strip 'v' prefix
        template_version = resolved_ref[1:]
    else:
        # Branch or commit hash - store as-is
        template_version = resolved_ref

    # Never pass private ``_`` keys to Copier.
    render_data = {k: v for k, v in copier_data.items() if not str(k).startswith("_")}

    # Generate project - Copier creates output_dir/project_slug via {{ project_slug }}/ wrapper
    # NOTE: _tasks removed from copier.yml - we run them ourselves below
    # Suppress Copier output unless --verbose flag is passed
    if reporter is not None:
        reporter.step("render", t("build.step.render"))
    try:
        run_copy(
            template_source,
            output_dir,  # Copier creates project_slug subdirectory from template
            data=render_data,
            answers_file=AnswerKeys.answers_path(project_slug),
            defaults=True,  # Use template defaults, overridden by our explicit data
            unsafe=False,  # No tasks in copier.yml anymore - we run them ourselves
            vcs_ref=resolved_ref,  # Use specified version if provided
            quiet=not is_verbose(),  # Silent unless --verbose
        )
    finally:
        if dev_template_dir is not None:
            dev_template_dir.cleanup()

    # Copier creates the project in output_dir/project_slug
    project_path = output_dir / project_slug

    # Store template version in answers file for future reference
    # Copier only writes fields defined in copier.yml, so we add this manually
    # This allows 'aegis update' to show "v0.4.1" instead of commit hash
    # Copier intermittently omits answers it considers "non-prompted" or
    # otherwise computed (observed for ``include_insights``, conditional
    # fields like ``worker_backend`` / ``scheduler_backend`` /
    # ``auth_oauth``, etc.). Patch any ``copier_data`` key Copier dropped
    # so downstream tooling (``aegis update``, ``aegis add-service``,
    # shared-file re-rendering) sees the project's real state.
    effective_data = dict(render_data)
    answers_file = project_path / AnswerKeys.ANSWERS_FILENAME
    if answers_file.exists():
        answers = yaml.safe_load(answers_file.read_text(encoding="utf-8")) or {}

        if template_version:
            answers["_template_version"] = template_version

        # Backfill any key Copier failed to persist. Specifically guards
        # against ``add-service`` regenerating shared files like
        # ``app/core/config.py`` with stale service flags (issue #686 —
        # Failure B).
        for key, value in render_data.items():
            if key not in answers:
                answers[key] = value

        answers_file.write_text(
            yaml.safe_dump(answers, default_flow_style=False), encoding="utf-8"
        )
        effective_data = answers

    # Clean up unwanted component files based on selection
    # This must happen BEFORE post-generation tasks (which run linting on the remaining files)
    cleanup_components(project_path, effective_data)

    # Sweep any empty .py stubs produced by whole-file Jinja gates
    # (``{% if include_X %}...{% endif %}`` templates render as
    # whitespace when the gate is False). Must precede the lint pass
    # below; ``make fix`` chokes on modules referenced from
    # ``__init__.py`` that are empty. See issue #686 — Failure A.
    from .manual_updater import sweep_empty_stubs

    swept = sweep_empty_stubs(project_path)
    if swept:
        verbose_print(f"   Swept {len(swept)} empty stub file(s)")

    # Run post-generation tasks with explicit working directory control
    # This ensures consistent behavior with Cookiecutter
    include_ai = effective_data.get(AnswerKeys.AI, False)
    database_engine = effective_data.get(
        AnswerKeys.DATABASE_ENGINE, StorageBackends.SQLITE
    )
    ai_needs_migrations = include_ai is True and group_on(
        AI_PERSISTENCE, effective_data
    )
    # Only run migrations automatically for SQLite (file-based, no server needed)
    # PostgreSQL requires a running server, so skip auto-migration
    is_sqlite = database_engine == StorageBackends.SQLITE
    # One source of truth for "which services ship a migration": the same
    # function that picks them, reading the same answers Copier rendered with.
    # A hand-kept copy of those answers drifted twice (documents shipped no
    # migration; RAG's knowledge tables folded into another service's).
    services = get_services_needing_migrations(effective_data)
    needs_migration_files = bool(services)
    run_migrations = needs_migration_files and is_sqlite

    # AI needs seeding when using persistence backend AND sqlite (postgres needs running server)
    ai_needs_seeding = ai_needs_migrations and is_sqlite

    # Type narrowing: python_version may be loaded as str or float (e.g. 3.13 from YAML)
    python_version_value = effective_data.get("python_version")
    python_version_str: str | None = (
        str(python_version_value)
        if isinstance(python_version_value, str | float | int)
        and not isinstance(python_version_value, bool)
        else None
    )

    # Skip LLM sync for postgres (requires running database server)
    should_skip_llm_sync = skip_llm_sync or not is_sqlite

    if reporter is not None:
        reporter.done("render")

    run_post_generation_tasks(
        project_path,
        include_migrations=run_migrations,
        python_version=python_version_str,
        seed_ai=ai_needs_seeding,
        skip_llm_sync=should_skip_llm_sync,
        project_slug=project_slug,
        reporter=reporter,
        migration_services=services,
    )

    # Initialize git repository for Copier updates
    # Copier requires a git-tracked project to perform updates

    try:
        subprocess.run(
            ["git", "init"],
            cwd=project_path,
            check=True,
            capture_output=True,
        )
        ensure_commit_identity(project_path)
        subprocess.run(
            ["git", "add", "."],
            cwd=project_path,
            check=True,
            capture_output=True,
        )
        # gc.auto=0: a plain commit may spawn a DETACHED background
        # ``git gc --auto`` that keeps repacking .git/objects after this
        # call returns — anything copying the fresh project (the test
        # cache, user scripts) then races loose-object deletion. The
        # user's own later git activity will gc normally.
        subprocess.run(
            [
                "git",
                "-c",
                "gc.auto=0",
                "commit",
                "-m",
                "Initial commit from Aegis Stack",
            ],
            cwd=project_path,
            check=True,
            capture_output=True,
        )
        verbose_print("Git repository initialized")
    except subprocess.CalledProcessError as e:
        print(f"Warning: Failed to initialize git repository: {e}")
        print("Run 'git init && git add . && git commit' manually")

    # Show docs/star links
    typer.echo()
    brand.muted(t("postgen.docs_link"))
    typer.echo()
    star = brand.accent_text("\u2605", bold=True)
    typer.echo(
        f"{star} {t('postgen.star_prompt')}\n  https://github.com/lbedner/aegis-stack"
    )

    # CRITICAL: Fix _src_path in .copier-answers.yml for future updates to work
    try:
        answers_file = project_path / AnswerKeys.ANSWERS_FILENAME
        if answers_file.exists():
            with open(answers_file, encoding="utf-8") as f:
                answers = yaml.safe_load(f)

            # Fix _src_path based on dev vs production mode
            if is_git_repo(template_root):
                answers["_src_path"] = f"git+file://{template_root}"
            else:
                answers["_src_path"] = GITHUB_TEMPLATE_URL

            # Persist conditional auth fields (Copier may omit conditional
            # questions from answers file when values are provided via data)
            if effective_data.get(AnswerKeys.AUTH):
                answers[AnswerKeys.AUTH_LEVEL] = effective_data.get(
                    AnswerKeys.AUTH_LEVEL, "basic"
                )
                answers[AnswerKeys.AUTH_RBAC] = effective_data.get(
                    AnswerKeys.AUTH_RBAC, False
                )
                answers[AnswerKeys.AUTH_ORG] = effective_data.get(
                    AnswerKeys.AUTH_ORG, False
                )

            with open(answers_file, "w", encoding="utf-8") as f:
                yaml.safe_dump(answers, f, default_flow_style=False, sort_keys=False)

            # Commit the updated .copier-answers.yml
            try:
                subprocess.run(
                    ["git", "add", AnswerKeys.ANSWERS_FILENAME],
                    cwd=project_path,
                    check=True,
                    capture_output=True,
                )
                subprocess.run(
                    [
                        "git",
                        "commit",
                        "-m",
                        "Fix .copier-answers.yml _src_path for template updates",
                    ],
                    cwd=project_path,
                    check=True,
                    capture_output=True,
                )
            except subprocess.CalledProcessError:
                pass

    except Exception:
        pass

    return project_path


def _normalize_plugin_name(raw_name: str) -> str:
    """Return the bare package name from a plugin name or PEP 508 requirement."""
    import re

    text = raw_name.strip()
    if not text:
        return ""
    try:
        from packaging.requirements import InvalidRequirement, Requirement

        return Requirement(text).name
    except (InvalidRequirement, ImportError):
        return re.split(r"[\s;@\[<>=!~]", text, maxsplit=1)[0].strip()


def extract_plugin_names(answers: dict[str, Any]) -> list[str]:
    """Return ordered, deduplicated plugin names recorded under ``_plugins``."""
    raw = answers.get("_plugins") or []
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    names: list[str] = []
    for item in raw:
        name: str | None = None
        if isinstance(item, dict):
            raw_name = item.get("name")
            if isinstance(raw_name, str) and raw_name.strip():
                name = _normalize_plugin_name(raw_name)
        elif isinstance(item, str) and item.strip():
            name = _normalize_plugin_name(item)
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def load_answers_for_init(source: Path) -> tuple[Path, dict[str, Any], list[str]]:
    """Resolve and load a saved ``.copier-answers.yml`` file or project directory.

    Returns ``(answers_file_path, raw_answers_dict, plugin_names)``.
    Raises ``FileNotFoundError`` when missing, ``OSError`` when unreadable,
    ``yaml.YAMLError`` when malformed YAML, or ``ValueError`` when not a mapping.
    """
    answers_file = source / AnswerKeys.ANSWERS_FILENAME if source.is_dir() else source
    if not answers_file.exists() or not answers_file.is_file():
        raise FileNotFoundError(str(answers_file))

    content = answers_file.read_text(encoding="utf-8")
    raw = yaml.safe_load(content)
    if not isinstance(raw, dict):
        raise ValueError("Answers file must contain a YAML mapping")

    return answers_file, raw, extract_plugin_names(raw)


def _copier_question_types(
    template_root: Path,
    *,
    vcs_ref: str | None = None,
    dev_mode: bool = False,
) -> dict[str, str | None] | None:
    """Return ``{question_name: type_str}`` for non-private keys in ``copier.yml``.

    Reads the schema from the same source Copier will render: working tree in
    ``dev_mode``, git ref (``vcs_ref`` or ``HEAD``) for a local git repo, or
    the installed ``copier.yml`` when no remote ``vcs_ref`` override is given.
    """
    raw_yaml: str | None = None
    if dev_mode:
        copier_yml = template_root / "copier.yml"
        if copier_yml.is_file():
            raw_yaml = copier_yml.read_text(encoding="utf-8")
    elif is_git_repo(template_root):
        from .copier_updater import resolve_version_to_ref

        resolved_ref = (
            resolve_version_to_ref(vcs_ref, template_root) if vcs_ref else "HEAD"
        )
        result = subprocess.run(
            ["git", "show", f"{resolved_ref}:copier.yml"],
            cwd=template_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode == 0:
            raw_yaml = result.stdout
    elif vcs_ref is None:
        copier_yml = template_root / "copier.yml"
        if copier_yml.is_file():
            raw_yaml = copier_yml.read_text(encoding="utf-8")

    if raw_yaml is None:
        return None
    schema = yaml.safe_load(raw_yaml)
    if not isinstance(schema, dict):
        return None
    return {
        str(k): (v.get("type") if isinstance(v, dict) else None)
        for k, v in schema.items()
        if not str(k).startswith("_")
    }


def generate_with_copier_from_answers(
    project_name: str,
    raw_answers: dict[str, Any],
    output_dir: Path,
    vcs_ref: str | None = None,
    skip_llm_sync: bool = False,
    dev_mode: bool = False,
    reporter: "BuildReporter | None" = None,
    template_path: str | None = None,
) -> Path:
    """Generate a new project directly from a saved Copier answers mapping.

    Only ``project_name``, ``project_slug``, and ``aegis_version`` are replaced;
    keys starting with ``_`` and answers this template version no longer defines
    are omitted, while newly added template questions take their defaults.
    """
    from .copier_updater import get_template_root

    template_root = get_template_root(template_path)
    question_types = _copier_question_types(
        template_root, vcs_ref=vcs_ref, dev_mode=dev_mode
    )

    copier_data: dict[str, Any] = {}
    for raw_key, value in raw_answers.items():
        key = str(raw_key)
        if key.startswith("_"):
            continue
        if question_types is not None and key not in question_types:
            continue
        if (
            question_types is not None
            and question_types[key] == "str"
            and isinstance(value, int | float)
            and not isinstance(value, bool)
        ):
            value = str(value)
        copier_data[key] = value

    project_slug = project_name.lower().replace(" ", "-").replace("_", "-")
    copier_data["project_name"] = project_name
    copier_data["project_slug"] = project_slug
    copier_data["aegis_version"] = __version__

    return _render_copier_project(
        copier_data,
        output_dir,
        vcs_ref=vcs_ref,
        skip_llm_sync=skip_llm_sync,
        dev_mode=dev_mode,
        reporter=reporter,
        template_path=template_path,
    )


def generate_with_copier(
    template_gen: TemplateGenerator,
    output_dir: Path,
    vcs_ref: str | None = None,
    skip_llm_sync: bool = False,
    dev_mode: bool = False,
    reporter: "BuildReporter | None" = None,
    template_path: str | None = None,
) -> Path:
    """
    Generate project using Copier template engine.

    Args:
        template_gen: Template generator with project configuration
        output_dir: Directory to create the project in
        vcs_ref: Git reference (tag, branch, or commit) to generate from
        skip_llm_sync: Whether to skip LLM catalog sync after generation
        template_path: A checkout to render from (``AEGIS_TEMPLATE_PATH``),
            so an installed CLI does not clone the template from GitHub

    Returns:
        Path to the generated project
    """
    # Get template context from template generator
    template_context = template_gen.get_template_context()

    python_version = template_context.get("python_version", DEFAULT_PYTHON_VERSION)

    # Convert template context to Copier data format
    # Copier uses boolean values instead of "yes"/"no" strings
    copier_data = {
        "project_name": template_context["project_name"],
        "project_slug": template_context["project_slug"],
        "project_description": template_context.get(
            "project_description",
            "A production-ready async Python application built with Aegis Stack",
        ),
        "author_name": template_context.get("author_name", "Your Name"),
        "author_email": template_context.get("author_email", "your.email@example.com"),
        "github_username": template_context.get("github_username", "your-username"),
        "version": template_context.get("version", "0.1.0"),
        "python_version": python_version,  # Uses override for RAG + Python 3.14
        "aegis_version": template_context.get("aegis_version", NO_AEGIS_VERSION),
        # include_<name> bools, one per optional component/service, derived
        # from the plugin registries (yes/no strings -> Copier booleans).
        **derive_include_flags(template_context),
        AnswerKeys.SCHEDULER_BACKEND: template_context[AnswerKeys.SCHEDULER_BACKEND],
        AnswerKeys.WORKER_BACKEND: template_context.get(
            AnswerKeys.WORKER_BACKEND, WorkerBackends.ARQ
        ),
        AnswerKeys.DATABASE_ENGINE: template_context.get(
            AnswerKeys.DATABASE_ENGINE, StorageBackends.SQLITE
        ),
        AnswerKeys.POSTGRES_PROVIDER: template_context.get(
            AnswerKeys.POSTGRES_PROVIDER, PostgresProviders.CONTAINER
        ),
        AnswerKeys.CACHE: False,  # Default to no
        AnswerKeys.AUTH_LEVEL: template_context.get(
            AnswerKeys.AUTH_LEVEL, AuthLevels.BASIC
        ),
        AnswerKeys.AUTH_RBAC: template_context.get(AnswerKeys.AUTH_RBAC, "no") == "yes",
        AnswerKeys.AUTH_ORG: template_context.get(AnswerKeys.AUTH_ORG, "no") == "yes",
        AnswerKeys.AUTH_OAUTH: template_context.get(AnswerKeys.AUTH_OAUTH, "no")
        == "yes",
        AnswerKeys.AUTH_GUEST: template_context.get(AnswerKeys.AUTH_GUEST, "no")
        == "yes",
        AnswerKeys.AI_FRAMEWORK: template_context.get(
            AnswerKeys.AI_FRAMEWORK, AIFrameworks.PYDANTIC_AI
        ),
        AnswerKeys.AI_PROVIDERS: template_context.get(
            AnswerKeys.AI_PROVIDERS, AIProviders.OPENAI
        ),
        AnswerKeys.AI_BACKEND: template_context.get(
            AnswerKeys.AI_BACKEND, StorageBackends.MEMORY
        ),
        AnswerKeys.AI_WITH_PERSISTENCE: template_context.get(
            AnswerKeys.AI_WITH_PERSISTENCE, "no"
        )
        == "yes",
        AnswerKeys.AI_RAG: template_context.get(AnswerKeys.AI_RAG, "no") == "yes",
        AnswerKeys.AI_VOICE: template_context.get(AnswerKeys.AI_VOICE, "no") == "yes",
        AnswerKeys.AI_EVALS: template_context.get(AnswerKeys.AI_EVALS, "no") == "yes",
        AnswerKeys.AI_RAG_EMBED_SERVER: template_context.get(
            AnswerKeys.AI_RAG_EMBED_SERVER, "no"
        )
        == "yes",
        # Derived by the template generator from the inference component.
        AnswerKeys.OLLAMA_MODE: template_context.get(
            AnswerKeys.OLLAMA_MODE, OllamaMode.NONE
        ),
        AnswerKeys.INFERENCE_ENGINE: template_context.get(
            AnswerKeys.INFERENCE_ENGINE, InferenceEngines.DEFAULT
        ),
        AnswerKeys.INFERENCE_PLACEMENT: template_context.get(
            AnswerKeys.INFERENCE_PLACEMENT, InferencePlacement.DEFAULT
        ),
        AnswerKeys.INFERENCE_SPEECH: template_context.get(
            AnswerKeys.INFERENCE_SPEECH, InferenceSpeech.DEFAULT
        ),
        AnswerKeys.INSIGHTS_GITHUB: template_context.get(
            AnswerKeys.INSIGHTS_GITHUB, "no"
        )
        == "yes",
        AnswerKeys.INSIGHTS_PYPI: template_context.get(AnswerKeys.INSIGHTS_PYPI, "no")
        == "yes",
        AnswerKeys.INSIGHTS_PLAUSIBLE: template_context.get(
            AnswerKeys.INSIGHTS_PLAUSIBLE, "no"
        )
        == "yes",
        AnswerKeys.INSIGHTS_REDDIT: template_context.get(
            AnswerKeys.INSIGHTS_REDDIT, "no"
        )
        == "yes",
        AnswerKeys.INSIGHTS_PER_USER: template_context.get(
            AnswerKeys.INSIGHTS_PER_USER, "no"
        )
        == "yes",
        AnswerKeys.PAYMENT_PROVIDER: template_context.get(
            AnswerKeys.PAYMENT_PROVIDER, PaymentProviders.DEFAULT
        ),
    }
    for key in (AnswerKeys.FINANCE_PLAID, AnswerKeys.FINANCE_SNAPTRADE):
        if key in template_context:
            copier_data[key] = template_context[key]

    # Any other component option (``secrets[database]`` -> secrets_backend);
    # the keys resolved explicitly above keep their values.
    for key, value in template_gen.option_answers().items():
        copier_data.setdefault(key, value)

    return _render_copier_project(
        copier_data,
        output_dir,
        vcs_ref=vcs_ref,
        skip_llm_sync=skip_llm_sync,
        dev_mode=dev_mode,
        reporter=reporter,
        template_path=template_path,
    )


def is_copier_project(project_path: Path) -> bool:
    """
    Check if a project was generated with Copier.

    Args:
        project_path: Path to the project directory

    Returns:
        True if project has .copier-answers.yml file
    """
    answers_file = project_path / AnswerKeys.ANSWERS_FILENAME
    return answers_file.exists()


def load_copier_answers(project_path: Path) -> dict[str, Any]:
    """
    Load existing Copier answers from a project.

    Args:
        project_path: Path to the project directory

    Returns:
        Dictionary of Copier answers

    Raises:
        FileNotFoundError: If .copier-answers.yml doesn't exist
        yaml.YAMLError: If answers file is corrupted
    """
    answers_file = project_path / AnswerKeys.ANSWERS_FILENAME

    if not answers_file.exists():
        raise FileNotFoundError(
            f"No .copier-answers.yml found in {project_path}. "
            "This doesn't appear to be a Copier-generated project."
        )

    try:
        with open(answers_file) as f:
            answers = yaml.safe_load(f)
            if answers is None:
                return {}
            return answers
    except yaml.YAMLError as e:
        raise yaml.YAMLError(f"Failed to parse .copier-answers.yml: {e}") from e
