"""``aegis add-service`` leaves a project that imports, for every service.

``add-service auth`` once left ``core/routes.py`` on its pre-auth render and
never wrote ``auth_sessions_tab.py``: the webserver crash-looped on
``cannot import name 'REGISTER_ROUTE'``, and no test imported what an add left.

The imports run in the project's own environment: flet, fastapi and the
services' SDKs are not installed in this one.
"""

import shutil

import pytest

from aegis.core.services import SERVICES
from tests.cli._project import done_on
from tests.cli.conftest import ProjectFactory
from tests.cli.test_utils import run_project_command

# Asked for by its bare name, the AI service asks back.
ASKED = {"ai": "ai[sqlite]"}

# What the webserver and the CLI import as they start. The first pulls in
# the dashboard (cards, modals, service tabs, core routes), which broke.
IMPORTS = (
    "import app.integrations.main; "
    "import app.cli.main; "
    "import app.components.backend.api.routing"
)


@pytest.mark.slow
@pytest.mark.parametrize("service", SERVICES)
def test_a_project_imports_after_a_service_is_added(
    project_factory: ProjectFactory, service: str
) -> None:
    project = project_factory("base_with_database")
    # A copied uv environment has a broken interpreter: the add makes its own.
    shutil.rmtree(project / ".venv", ignore_errors=True)

    done_on(project, "add-service", ASKED.get(service, service))

    imported = run_project_command(
        ["uv", "run", "python", "-c", IMPORTS], project, timeout=300
    )
    assert imported.success, imported.stderr
