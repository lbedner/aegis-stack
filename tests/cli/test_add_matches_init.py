"""A part added later leaves the project as ``init`` with it would (issue
#814): what it changes, and no more."""

from pathlib import Path
from typing import Any

import pytest

from aegis.core.component_files import (
    PROJECT_SLUG_PLACEHOLDER,
    get_component_files,
    get_template_path,
)
from aegis.core.manual_updater import ManualUpdater
from aegis.core.template_cleanup import run_ruff_on_text
from tests.cli._project import add_files_of, regenerate
from tests.cli.conftest import ProjectFactory

# With the tests that generate whole stacks: see test_edited_shared_files.py.
pytestmark = pytest.mark.xdist_group("generated_stacks")

API = "app/components/backend/api"
DEPS = f"{API}/deps.py"
STATIC = "app/components/web_frontend/static"
MIGRATION_SKILL = ".claude/skills/add-model-and-migration/SKILL.md"
FINANCE_ANALYST = f"{API}/finance/analyst.py"
FINANCE_MODELS = "app/services/finance/models/base.py"


def is_for_admins(project_path: Path, router: str) -> bool:
    """Whether a router asks for an admin: it depends on ``get_admin_reader``,
    which lets anyone read until auth arrives and re-renders it."""
    deps = (project_path / "app/services/shared/deps.py").read_text()
    gated = "dependencies=[Depends(get_admin_reader)]"
    return gated in (project_path / router).read_text() and "is_admin(user)" in deps


# The files every part shares ----------------------------------------------


@pytest.mark.parametrize(
    ("stack", "part", "file", "text"),
    [
        # Not dropped with the rules a project's ruff has for this one file.
        ("base_with_database", "payment", DEPS, "get_payment_service"),
        # Or the database is never backed up.
        (
            "base_with_database",
            "scheduler",
            "app/services/system/scheduled_jobs.py",
            "backup_database_job",
        ),
        # Or a page opens for someone who is signed out.
        (
            "base",
            "auth",
            "app/components/frontend/core/routing.py",
            "LOGIN_ROUTE",
        ),
    ],
)
def test_a_shared_file_gains_what_the_part_needs(
    project_factory: ProjectFactory, stack: str, part: str, file: str, text: str
) -> None:
    project = project_factory(stack)
    assert text not in (project / file).read_text()
    regenerate(project, **{f"include_{part}": True})
    after = (project / file).read_text()
    assert text in after
    assert after.endswith("\n")


@pytest.mark.parametrize(
    ("stack", "router"),
    [
        ("base", f"{API}/metrics.py"),
        # The scheduler's own file, which its add wrote (#1217): "Run Now" and
        # the jobs stayed open to anyone.
        ("base_with_scheduler_sqlite", f"{API}/scheduler.py"),
    ],
)
def test_auth_guards_what_was_open_before_it(
    project_factory: ProjectFactory, stack: str, router: str
) -> None:
    project = project_factory(stack)
    assert not is_for_admins(project, router)
    add_files_of(project, "auth")
    assert is_for_admins(project, router)


def test_a_files_own_ruff_rules_hold_while_it_is_compared(
    project_factory: ProjectFactory,
) -> None:
    """``deps.py`` may import what it does not use: others import it there."""
    source = '"""Re-export shim."""\n\nfrom app.core.config import settings\n'
    result = run_ruff_on_text(source, project_factory("base"), "", rel_path=DEPS)
    assert result is not None
    assert "settings" in result


def test_an_add_leaves_what_it_does_not_change_to_an_update(
    project_factory: ProjectFactory,
) -> None:
    """A project older than its CLI gained every file the newer template had,
    tests of a feature whose code never came among them (#2029). Nor does it
    make a file of a component that is not there."""
    not_there = [
        "app/core/cpus.py",
        ".claude/skills/add-api-endpoint/SKILL.md",
        ".claude/skills/change-the-stack/SKILL.md",
    ]
    project = project_factory("base")
    for path in not_there:
        (project / path).unlink()

    updated, _ = regenerate(project, include_redis=True, include_insights=True)

    assert updated
    for path in (*not_there, "app/components/scheduler/main.py"):
        assert not (project / path).exists(), path
        assert path not in updated


# Files that come with a combination of parts ------------------------------


def _project(project_factory: ProjectFactory, stack: str) -> Path:
    if stack != "finance":
        return project_factory(stack)
    project = project_factory("scheduler_and_database")
    add_files_of(project, "finance")
    return project


@pytest.mark.parametrize(
    ("stack", "part", "answers", "file"),
    [
        ("base_with_database", "payment", {}, MIGRATION_SKILL),
        # Finance's own, once there is an AI that keeps its data: the routes
        # and the conftest import it.
        ("finance", "ai", {"ai_backend": "sqlite"}, FINANCE_ANALYST),
    ],
)
def test_the_add_that_completes_it_brings_the_file(
    project_factory: ProjectFactory,
    stack: str,
    part: str,
    answers: dict[str, Any],
    file: str,
) -> None:
    project = _project(project_factory, stack)
    assert not (project / file).exists()
    add_files_of(project, part, **answers)
    assert (project / file).read_text().strip()


@pytest.mark.parametrize(
    ("stack", "part", "file"),
    [
        ("base_with_auth_service", "redis", MIGRATION_SKILL),
        # Auth changes what it says, which is not to ask for it.
        ("finance", "auth", FINANCE_MODELS),
    ],
)
def test_a_file_the_project_deleted_stays_deleted(
    project_factory: ProjectFactory, stack: str, part: str, file: str
) -> None:
    project = _project(project_factory, stack)
    (project / file).unlink()
    add_files_of(project, part)
    assert not (project / file).exists()


def test_basic_auth_brings_nothing_of_orgs_or_htmx(
    project_factory: ProjectFactory,
) -> None:
    gated = [
        "app/models/org.py",
        f"{API}/orgs",
        "app/components/web_frontend",
    ]
    asked_for = get_component_files(
        "auth", answers={"include_auth_org": True, "include_htmx": True}
    )
    for path in gated:
        assert any(file.startswith(path) for file in asked_for), path

    project = project_factory("base")
    add_files_of(project, "auth", auth_level="basic")

    orgs_tab = "app/components/frontend/dashboard/modals/auth_orgs_tab.py"
    assert not [path for path in [*gated, orgs_tab] if (project / path).exists()]


# Files that are not text --------------------------------------------------


def test_htmx_brings_its_images_and_keeps_the_projects_own(
    project_factory: ProjectFactory,
) -> None:
    """Byte for byte (#1975)."""
    project = project_factory("base")
    favicon = project / STATIC / "favicon.png"
    updater = ManualUpdater(project)
    # Asked of every file that is gone when an option is added.
    assert updater._renders(f"{STATIC}/{favicon.name}", updater.answers)
    favicon.parent.mkdir(parents=True)
    favicon.write_bytes(b"mine")

    add_files_of(project, "htmx")

    shipped = get_template_path() / PROJECT_SLUG_PLACEHOLDER / STATIC
    images = [image for image in shipped.glob("*.png") if image.name != favicon.name]
    assert images
    for image in images:
        assert (project / STATIC / image.name).read_bytes() == image.read_bytes()
    assert favicon.read_bytes() == b"mine"
