"""Which files the render-diff engine (``aegis.core.render_diff``) may touch:
only those no component or service claims. Otherwise it creates, overwrites or
merges a component's own files in a project that never selected it.

The boundary is derived, not listed: a file is owned if some spec's
``FileManifest`` has it (any extras group, folders expanded).
"""

from __future__ import annotations

from pathlib import Path

from aegis.core.component_files import (
    get_all_owned_paths,
    get_component_files,
    get_shared_scope,
    get_template_path,
)
from aegis.core.components import COMPONENTS
from aegis.core.plugins.discovery import discover_plugins
from aegis.core.render_diff import RenderDiffEngine, build_template_env
from aegis.core.services import SERVICES

OWNED = {
    "app/components/scheduler/__init__.py",
    # It depends on the worker's answers, but an unrelated operation must
    # never create it: ``get_cross_spec_scope`` re-renders it where it exists.
    "app/components/scheduler/main.py",
    # Every backend's variant ships in the template tree, pruned after the
    # render: all are the worker's, not only the chosen one's.
    "app/components/worker/pools_dramatiq.py",
    "app/components/worker/pools_taskiq.py",
    "app/components/backend/api/worker_dramatiq.py",
    # From a directory in the manifest.
    "app/components/backend/api/auth/router.py",
}
# Files with content for several components: claimed by one, another's
# add or remove would skip them.
SHARED = {
    "docker-compose.yml",
    "pyproject.toml",
    "app/core/config.py",
    "app/components/backend/api/deps.py",
    "app/components/backend/api/routing.py",
    "AGENTS.md",
    "CLAUDE.md",
    "README.md",
    "Dockerfile",
}
UNSAFE = {
    # Reads Copier's own ``_copier_conf``, which a bare render cannot supply.
    ".copier-answers.yml",
    # Branches on the database engine; ``bootstrap_alembic`` owns whether it
    # exists, as a project may have no migrations.
    "alembic/env.py",
}


def test_what_the_specs_own() -> None:
    owned = get_all_owned_paths()
    assert owned >= OWNED
    for name in (*COMPONENTS, *SERVICES):
        assert owned.issuperset(get_component_files(name, full=True)), name


def test_what_the_engine_may_touch() -> None:
    assert get_shared_scope(SHARED | OWNED | UNSAFE) == sorted(SHARED)


def test_plugin_files_are_kept_out_by_discovery_alone() -> None:
    """A plugin's files are its own: ``install_plugin_template_tree``
    re-renders them wholesale on upgrade, and the engine must never backfill,
    overwrite or merge them. Today they stay out only because the engine
    walks aegis's own template tree; ``get_all_owned_paths`` does not know
    them. If plugin trees ever join discovery, it has to, and the last
    assert is then the other way round."""
    files = {
        path
        for spec in discover_plugins()
        for group in (spec.files.primary, *spec.files.extras.values())
        for path in group
    }
    root = get_template_path()
    engine = RenderDiffEngine(
        jinja_env=build_template_env(root),
        template_root=root,
        project_path=Path("/nonexistent"),
    )
    assert "app/services/test_plugin" in files
    assert not [p for p in engine.discover_paths() if p.startswith(tuple(files))]
    assert set(get_shared_scope(files)) == files
