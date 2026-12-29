"""A project the CLI is run on: asked to change, and read back."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from packaging.requirements import Requirement

from aegis.core.manual_updater import ManualUpdater, UpdateResult
from aegis.core.project_deps import dependencies
from tests.core._compose import load

from .test_utils import CLITestResult, run_aegis_command

CARDS = "app/components/frontend/dashboard/cards"
MODALS = "app/components/frontend/dashboard/modals"


def answers_only(path: Path, **answers: Any) -> Path:
    """A project that is only its answers: all a refusal reads."""
    (path / ".git").mkdir()
    (path / ".copier-answers.yml").write_text(yaml.safe_dump(answers))
    return path


def run_on(project: Path, *command: str) -> CLITestResult:
    return run_aegis_command(*command, "--project-path", str(project), "--yes")


def done_on(project: Path, *command: str) -> list[str]:
    """What the command says, line by line, once it has succeeded."""
    result = run_on(project, *command)
    assert result.success, result.stderr
    return result.stdout.splitlines()


def add_files_of(project: Path, part: str, **answers: Any) -> None:
    """``part`` added as ``aegis add`` does, up to its files: nothing is
    installed or migrated."""
    result = ManualUpdater(project).add_component(part, answers, run_post_gen=False)
    assert result.success, result.error_message


def regenerate(project: Path, **changed: bool | str) -> tuple[list[str], list[str]]:
    """The files its parts share, for ``changed`` answers: those written, and
    those left to merge by hand."""
    updater = ManualUpdater(project)
    written, _, by_hand = updater._regenerate_shared_files(
        {**updater.answers, **changed}
    )
    return written, by_hand


def services_of(project: Path) -> dict[str, Any]:
    return load((project / "docker-compose.yml").read_text())["services"]


def dependencies_of(project: Path) -> set[str]:
    """The names of what the project's pyproject declares."""
    declared = dependencies(project)
    assert declared
    return {Requirement(each).name for each in declared}


def changes_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> list[tuple[str, dict[str, Any]]]:
    """Each part the updater is asked to add or remove, and with which
    answers. It changes nothing, and says that it did."""
    asked: list[tuple[str, dict[str, Any]]] = []

    def change(
        _: ManualUpdater, part: str, answers: dict[str, Any] | None = None, **__: Any
    ) -> UpdateResult:
        asked.append((part, answers or {}))
        return UpdateResult(component=part, success=True)

    for method in ("add_component", "remove_component"):
        monkeypatch.setattr(ManualUpdater, method, change)
    return asked
