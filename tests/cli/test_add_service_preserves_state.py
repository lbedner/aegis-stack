"""``add-service`` must not destroy what earlier services gave the project
(#686)."""

import pytest

from .conftest import ProjectFactory
from .test_utils import run_aegis_command


@pytest.mark.slow
def test_adding_auth_keeps_insights_working(project_factory: ProjectFactory) -> None:
    project = project_factory("insights_full")
    config = project / "app/core/config.py"
    insights = ("    INSIGHT_GITHUB_OWNER: ", "    INSIGHT_GITHUB_REPO: ")
    before = config.read_text()
    assert all(field in before for field in insights)

    result = run_aegis_command(
        "add-service", "auth", "--project-path", str(project), "--yes"
    )
    assert result.success, result.stderr

    # The shared file is re-rendered with both services on: without its
    # fields, ``.env`` still holds their values and the next boot refuses them.
    after = config.read_text()
    assert "    AUTH_ENABLED: bool = True" in after
    assert all(field in after for field in insights)
    # A template gated end to end left a 0-byte file at init, which the add
    # took for the user's own and kept, and the frontend failed to import.
    login = project / "app/components/frontend/auth/login_view.py"
    assert "class LoginView" in login.read_text()
