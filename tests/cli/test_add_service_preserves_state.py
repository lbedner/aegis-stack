"""``add-service`` must not destroy what earlier services gave the project
(#686): the shared files are rendered again with every service on."""

from pathlib import Path

import pytest

from aegis.core.copier_manager import load_copier_answers
from tests._git import git

from ._project import done_on
from .conftest import ProjectFactory

# Settings only that service brings. Without one, ``.env`` still holds its
# value and the next boot refuses it.
AUTH = ("    AUTH_ENABLED: bool = True", "    REFRESH_TOKEN_EXPIRE_DAYS: ")
INSIGHTS = ("    INSIGHT_GITHUB_OWNER: ", "    INSIGHT_PYPI_PACKAGE: ")


def _add(project: Path, service: str) -> str:
    """The project's settings, once it has ``service`` too."""
    done_on(project, "add-service", service)
    # A template gated end to end left a 0-byte file at init, which the add
    # took for the user's own and kept, and the app failed to import.
    empty = [
        path
        for path in (project / "app").rglob("*.py")
        if path.name != "__init__.py" and not path.read_text().strip()
    ]
    assert empty == []
    return (project / "app/core/config.py").read_text()


@pytest.mark.slow
def test_adding_insights_keeps_auth(project_factory: ProjectFactory) -> None:
    settings = _add(project_factory("base_with_auth_service"), "insights")

    assert [line for line in AUTH + INSIGHTS if line not in settings] == []


@pytest.mark.slow
def test_adding_auth_keeps_an_insights_the_answers_forgot(
    project_factory: ProjectFactory,
) -> None:
    """The answers file had lost its flags, as an old release left it: they
    are read back from the project first."""
    project = project_factory("insights_full")
    answers = project / ".copier-answers.yml"
    kept = [
        line
        for line in answers.read_text().splitlines()
        if not line.startswith(("include_insights", "insights_"))
    ]
    answers.write_text("\n".join(kept) + "\n")
    git(project, "commit", "-qam", "answers")

    settings = _add(project, "auth")

    assert load_copier_answers(project)["include_insights"] is True
    assert [line for line in AUTH + INSIGHTS if line not in settings] == []
