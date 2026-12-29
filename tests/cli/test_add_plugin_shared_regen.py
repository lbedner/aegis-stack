"""A plugin added to a project is in the files every part shares."""

import pytest

from aegis.core.manual_updater import ManualUpdater
from tests._plugins import plugin
from tests.cli._project import dependencies_of
from tests.cli.conftest import ProjectFactory

# With the tests that generate whole stacks: see test_edited_shared_files.py.
pytestmark = pytest.mark.xdist_group("generated_stacks")


def test_its_dependency_reaches_the_project(project_factory: ProjectFactory) -> None:
    """The shared files are written from the answers before and after the add.
    Saved first, the two are the same, and no file changes."""
    project = project_factory("base")
    spec = plugin("marker", pyproject_deps=["aegis-stack-marker-dep>=9.9.9"])

    result = ManualUpdater(project).add_plugin(
        spec=spec, plugin_module_name="tests", run_post_gen=False
    )

    assert result.success, result.error_message
    assert "aegis-stack-marker-dep" in dependencies_of(project)
    assert "pyproject.toml" in result.shared_files_updated
    # The next plugin's updater reads what is there from the disk.
    [entry] = ManualUpdater(project).answers["_plugins"]
    assert entry["name"] == "marker"
