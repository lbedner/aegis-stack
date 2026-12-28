"""What an add does to a project before it renders anything (issue #686).

* ``sweep_empty_stubs``: a file whose whole text is behind a flag renders
  empty at init, and no later add touches it, so it is deleted.
* ``ManualUpdater.reconcile_answers_from_disk``: an answers file with no
  flag for a service the project has would render ``app/core/config.py``
  without its settings, so the flag is read off the disk and saved.

On a whole project: tests/cli/test_issue_686_integration.py.
"""

from pathlib import Path
from typing import Any

import pytest

from aegis.core.copier_manager import load_copier_answers
from aegis.core.manual_updater import ManualUpdater, sweep_empty_stubs
from aegis.core.services import SERVICES
from tests._files import write_tree

ANSWERS = """\
# Changes here will be overwritten by Copier; NEVER EDIT MANUALLY
project_name: Demo
project_slug: demo
_commit: None
_src_path: aegis/templates/copier-aegis-project
"""
LOGIN = "app/components/frontend/auth/login_view.py"
PLAIN = "class AuthService: ...\n"
GATED = f"{PLAIN}\ndef require_role(*roles: str):\n    ...\n"
RBAC = {"include_auth": True, "auth_level": "rbac", "include_auth_rbac": True}
ORG = RBAC | {"auth_level": "org", "include_auth_org": True}


def _project(root: Path, files: dict[str, str], answers: str = "") -> Path:
    write_tree(root, {".copier-answers.yml": ANSWERS + answers, **files})
    return root


@pytest.mark.parametrize(
    ("files", "only", "deleted"),
    [
        ({LOGIN: "   \n\n"}, None, [LOGIN]),
        ({LOGIN: ""}, None, [LOGIN]),
        ({LOGIN: "", "app/components/frontend/auth/own.py": "x = 1"}, None, [LOGIN]),
        ({"app/main.py": "print('hi')\n"}, None, []),
        # Empty on purpose: it marks a package.
        ({"app/services/auth/__init__.py": ""}, None, []),
        # Written by a person, however short.
        ({"alembic/versions/001_init.py": ""}, None, []),
        ({".venv/stub.py": ""}, None, []),
        ({".git/stub.py": ""}, None, []),
        ({"__pycache__/stub.py": ""}, None, []),
        ({"node_modules/stub.py": ""}, None, []),
        # An add names what its templates may have left empty: an empty
        # module of the project's own is not one.
        ({"app/main.py": "", LOGIN: ""}, {LOGIN}, [LOGIN]),
    ],
)
def test_an_empty_file_left_by_a_template_is_deleted(
    tmp_path: Path, files: dict[str, str], only: set[str] | None, deleted: list[str]
) -> None:
    """With each folder that leaves empty."""
    project = _project(tmp_path, files)
    assert sweep_empty_stubs(project, only=only) == deleted
    left = {
        path.relative_to(project).as_posix()
        for path in project.rglob("*")
        if path.is_file() or not any(path.iterdir())
    }
    assert left == {".copier-answers.yml", *files} - set(deleted)


# RBAC has no module of its own: it is what the service module gates.
@pytest.mark.parametrize(
    ("text", "has_orgs", "read"),
    [
        (PLAIN, False, {"include_auth": True}),
        (GATED, False, RBAC),
        (PLAIN, True, ORG),
        (GATED, True, ORG),
    ],
)
# Where the modules are, where they were before the domains move, and before
# the auth restructure: an older project is read too.
@pytest.mark.parametrize(
    ("service", "orgs"),
    [
        ("service.py", "domains/orgs/organizations.py"),
        ("service.py", "orgs.py"),
        ("auth_service.py", "org_service.py"),
    ],
)
def test_the_auth_level_is_read_off_its_modules(
    tmp_path: Path,
    service: str,
    orgs: str,
    text: str,
    has_orgs: bool,
    read: dict[str, Any],
) -> None:
    files = {service: text} | ({orgs: "class OrgService: ...\n"} if has_orgs else {})
    project = _project(tmp_path, {f"app/services/auth/{f}": files[f] for f in files})
    assert ManualUpdater(project).reconcile_answers_from_disk() == read


@pytest.mark.parametrize("service", [name for name in SERVICES if name != "auth"])
def test_a_service_on_disk_is_read_and_saved(tmp_path: Path, service: str) -> None:
    """By its spec's ``marker_path``, so a new one is covered by saying it."""
    project = _project(tmp_path, {f"{SERVICES[service].marker_path}/any.py": "x = 1\n"})
    # Meetings had the runner in it before that was a component.
    has = [service, "runner"] if service == "meetings" else [service]
    flags = {f"include_{name}": True for name in has}

    updater = ManualUpdater(project)

    assert updater.reconcile_answers_from_disk() == flags
    assert flags.items() <= updater.answers.items()
    assert flags.items() <= load_copier_answers(project).items()


def test_a_flag_is_added_beside_an_answer_the_project_gave(tmp_path: Path) -> None:
    files = {"app/services/meetings/service.py": "x = 1\n"}
    project = _project(tmp_path, files, "include_meetings: true\n")
    ManualUpdater(project)
    assert load_copier_answers(project)["include_runner"] is True


def test_the_insight_sources_are_read_off_the_collectors(tmp_path: Path) -> None:
    path = "app/services/insights/adapters/collectors/collection.py"
    text = "from x import GitHubTrafficCollector, PyPICollector\n"
    read = ManualUpdater(_project(tmp_path, {path: text})).reconcile_answers_from_disk()
    assert read == {
        "include_insights": True,
        "insights_github": True,
        "insights_pypi": True,
        "insights_plausible": False,
        "insights_reddit": False,
    }


@pytest.mark.parametrize("answers", ["", "include_comms: true\n"])
def test_nothing_on_disk_changes_no_answer(tmp_path: Path, answers: str) -> None:
    """The file is not written again, nor a flag it has turned off."""
    file = _project(tmp_path, {}, answers) / ".copier-answers.yml"
    before = file.stat().st_mtime_ns
    assert ManualUpdater(tmp_path).reconcile_answers_from_disk() == {}
    assert file.stat().st_mtime_ns == before
    assert file.read_text() == ANSWERS + answers
