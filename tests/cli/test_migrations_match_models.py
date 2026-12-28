"""The generated revisions and the generated models describe one schema.

Revisions are derived from the models by ``app/cli/migrate_gen.py`` inside
the generated project. This replays them onto a real Postgres, the engine
whose reflection is faithful and where the finance schema exists, and
asserts alembic's ``compare_metadata`` finds nothing either way. The
generated project's own ``tests/test_model_registry.py`` runs the same
check against a scratch SQLite on every stack; this is the Postgres oracle.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from .conftest import fresh_postgres
from .test_utils import run_project_command

pytestmark = [
    pytest.mark.slow,
    pytest.mark.postgres,
    pytest.mark.xdist_group("generated_stacks"),
]

STACKS = {
    "everything": (
        ["database[postgres]", "scheduler", "worker", "redis"],
        ["auth[org]", "ai[sqlite]", "insights", "payment", "blog", "comms"],
    ),
    "finance_auth": (["database[postgres]", "scheduler"], ["auth", "finance"]),
    # Search's full-text index is the revision's own (no model declares it).
    "meetings": (["database[postgres]", "browser", "runner"], ["meetings"]),
}


@pytest.mark.parametrize("stack", sorted(STACKS))
def test_generated_revisions_rebuild_the_models_schema(
    project_factory, stack: str
) -> None:
    url = fresh_postgres(f"aegis-oracle-{stack}")
    components, services = STACKS[stack]
    project: Path = project_factory(components=components, services=services)
    # The cache copy carries a venv whose interpreter links are only valid
    # at the cache's own path; sync a fresh one here (as the db fixtures do).
    shutil.rmtree(project / ".venv", ignore_errors=True)
    sync = run_project_command(["uv", "sync"], project, timeout=600, step_name="sync")
    assert sync.success, sync.stderr[-800:]

    env = {
        "VIRTUAL_ENV": "",
        "LOGFIRE_TOKEN": "",
        "DATABASE_URL": url,
        "DATABASE_URL_LOCAL": url,
    }

    check = run_project_command(
        ["uv", "run", "python", "-m", "app.cli.migrate_gen", "--check", "--url", url],
        project,
        timeout=600,
        step_name="oracle",
        env_overrides=env,
    )
    assert check.success, (
        f"{stack}: revisions do not rebuild the models\n"
        + check.stdout[-2000:]
        + check.stderr[-1500:]
    )
    assert json.loads(check.stdout.strip().splitlines()[-1]) == []
