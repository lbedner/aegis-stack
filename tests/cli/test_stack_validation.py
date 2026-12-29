"""Every stack of the matrix (``_stacks.py``) installs, lints, type-checks,
passes its own tests and answers its CLI."""

from collections.abc import Callable
from pathlib import Path

import pytest

from ._stacks import STACK_COMBINATIONS, StackCombination
from .test_utils import CLITestResult, run_project_command, run_quality_checks

pytestmark = [pytest.mark.slow, pytest.mark.xdist_group("generated_stacks")]


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_stack_full_validation(
    combination: StackCombination, generated_stack: Callable[[StackCombination], Path]
) -> None:
    """One pass over each stack. The lint step has fixed what it can, so what
    it still reports ships in generated output (#866)."""
    project = generated_stack(combination)

    def answers(*command: str) -> CLITestResult:
        return run_project_command(
            ["uv", "run", combination.project_slug, *command],
            project,
            step_name=" ".join(command),
            env_overrides={"VIRTUAL_ENV": ""},
        )

    results = [
        *run_quality_checks(project),
        answers("--help"),
        answers("health", "status", "--help"),
    ]
    # A stack that keeps its agents in SQLite comes with the default one. (No
    # Postgres runs here to ask.)
    if any(s.startswith("ai[") and "sqlite" in s for s in combination.services):
        agents = answers("agents", "list")
        assert "assistant" in agents.stdout, agents.stdout + agents.stderr
        results.append(agents)

    failed = [
        f"{step.step} ({step.duration:.0f}s): {step.error_message}\n"
        f"{step.stdout}\n{step.stderr}"
        for step in results
        if not step.success
    ]
    assert not failed, "\n\n".join(failed)
