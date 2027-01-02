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


def test_ai_setup_steps_for_ollama(capsys: pytest.CaptureFixture[str]) -> None:
    from aegis.commands.add_service import _print_ai_setup

    _print_ai_setup("demo", ["ollama"])
    out = capsys.readouterr().out

    assert "AI_PROVIDER" not in out
    assert "API_KEY" not in out
    assert "   1. Test with CLI: demo ai chat" in out


def test_ai_setup_steps_for_anthropic(capsys: pytest.CaptureFixture[str]) -> None:
    from aegis.commands.add_service import _print_ai_setup

    _print_ai_setup("demo", ["anthropic"])
    out = capsys.readouterr().out

    assert "AI_PROVIDER" not in out
    assert "OPENAI_API_KEY" not in out
    assert "   1. Set provider API key (ANTHROPIC_API_KEY, etc.)" in out
    assert "   2. Test with CLI: demo ai chat" in out


def test_ai_setup_steps_without_providers(capsys: pytest.CaptureFixture[str]) -> None:
    from aegis.commands.add_service import _print_ai_setup

    _print_ai_setup("demo", [])
    out = capsys.readouterr().out

    assert "   1. Set AI_PROVIDER in .env" in out
    assert "   2. Set provider API key (OPENAI_API_KEY, etc.)" in out
    assert "   3. Test with CLI: demo ai chat" in out


def test_add_service_lists_bracketed_database_as_required_component(
    tmp_path: object,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess
    from pathlib import Path

    import yaml
    from typer.testing import CliRunner

    from aegis.__main__ import app
    from aegis.commands import add_service as add_service_mod
    from aegis.core.manual_updater import UpdateResult

    project = Path(str(tmp_path)) / "demo-project"
    project.mkdir()
    (project / ".copier-answers.yml").write_text(
        yaml.safe_dump(
            {
                "project_name": "Demo Project",
                "project_slug": "demo-project",
                "_commit": "None",
                "_src_path": "aegis/templates/copier-aegis-project",
            }
        )
    )
    (project / "pyproject.toml").write_text(
        '[project]\nname = "demo-project"\ndependencies = ["fastapi"]\n'
    )
    subprocess.run(["git", "init", "-q"], cwd=project, check=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.invalid"], cwd=project, check=True
    )
    subprocess.run(["git", "config", "user.name", "Test"], cwd=project, check=True)
    subprocess.run(["git", "add", "."], cwd=project, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=project, check=True)

    monkeypatch.setattr(
        add_service_mod.ManualUpdater,
        "add_component",
        lambda self, component, *args, **kwargs: UpdateResult(
            success=True, component=component
        ),
    )
    monkeypatch.setattr(
        add_service_mod.ManualUpdater,
        "add_service",
        lambda self, component, *args, **kwargs: UpdateResult(
            success=True, component=component
        ),
    )
    monkeypatch.setattr(
        add_service_mod.ManualUpdater,
        "reconcile_answers_from_disk",
        lambda self: {},
    )
    monkeypatch.setattr(
        add_service_mod, "create_backup_point", lambda path: "backup-tag"
    )
    monkeypatch.setattr(add_service_mod, "cleanup_backup_tag", lambda path, tag: None)

    result = CliRunner().invoke(
        app,
        [
            "add-service",
            "ai[sqlite,ollama]",
            "--project-path",
            str(project),
            "--yes",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "database[sqlite]:" in result.output
    assert "AI_PROVIDER" not in result.output
    assert "API_KEY" not in result.output
    assert "   1. Test with CLI: demo-project ai chat" in result.output
