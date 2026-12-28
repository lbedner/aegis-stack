"""What CI holds to because anyone may open a pull request."""

import json
import re
import shutil
import subprocess
from typing import Any

import pytest

from tests.core.test_workflow_checkout import WORKFLOWS, _workflow

NAMES = sorted(path.name for path in WORKFLOWS.glob("*.yml"))
# Jobs of the stack matrix that hold nothing (``evals``), or are required by
# their own name (``conformance`` is the check called Illiana).
NOT_GATED = {"evals", "conformance", "stacks"}


def _stacks() -> dict[str, Any]:
    return _workflow("stack-matrix.yml")["jobs"]["stacks"]


def test_the_stacks_check_waits_for_every_job_of_the_matrix() -> None:
    """A job left out could fail with the merge button still working."""
    jobs = set(_workflow("stack-matrix.yml")["jobs"])

    assert set(_stacks()["needs"]) == jobs - NOT_GATED


@pytest.mark.skipif(not shutil.which("jq"), reason="the runner has jq")
@pytest.mark.parametrize(
    ("changes", "validate", "passes"),
    [
        ("success", "success", True),
        ("success", "skipped", True),  # nothing a stack depends on changed
        ("success", "failure", False),
        ("success", "cancelled", False),
        ("failure", "skipped", False),  # skipped because nobody could tell
    ],
)
def test_the_stacks_check_passes_only_what_passed_or_was_not_needed(
    changes: str, validate: str, passes: bool
) -> None:
    needs = {"changes": {"result": changes}, "validate": {"result": validate}}
    (step,) = _stacks()["steps"]
    ran = subprocess.run(
        ["bash", "-c", step["run"]],
        env={"NEEDS": json.dumps(needs), "PATH": "/usr/bin:/bin:/opt/homebrew/bin"},
        capture_output=True,
        check=False,
    )

    assert (ran.returncode == 0) is passes


@pytest.mark.parametrize("name", NAMES)
def test_a_workflow_says_what_its_token_may_do(name: str) -> None:
    assert "permissions" in _workflow(name)


@pytest.mark.parametrize("name", NAMES)
def test_an_action_is_pinned_to_a_commit(name: str) -> None:
    """A tag can be moved to other code; a commit cannot."""
    text = (WORKFLOWS / name).read_text()
    used = re.findall(r"^\s*(?:- )?uses: (\S+)", text, re.MULTILINE)

    assert [use for use in used if not re.search(r"@[0-9a-f]{40}$", use)] == []


@pytest.mark.parametrize("name", NAMES)
def test_a_workflow_with_our_token_never_runs_their_code(name: str) -> None:
    """``pull_request_target`` runs with a token that can write, on a
    stranger's pull request: it may read about the change, never check it
    out, and never paste a stranger's words into a shell."""
    loaded = _workflow(name)
    if "pull_request_target" not in loaded[True]:  # YAML reads ``on`` as True
        return
    steps = [step for job in loaded["jobs"].values() for step in job["steps"]]

    used = {step["uses"].split("@")[0] for step in steps if "uses" in step}
    assert used <= {"actions/create-github-app-token"}
    assert not [step for step in steps if "${{" in step.get("run", "")]


def test_the_check_is_posted_by_illiana_and_her_token_can_do_no_more() -> None:
    """A stranger's own job is run by the workflow's bot, so a verdict from
    the bot could be theirs. Main takes this one from her app alone."""
    workflow = _workflow("sensitive-files.yml")
    mint, judge = workflow["jobs"]["look"]["steps"]
    allowed = {k: v for k, v in mint["with"].items() if k.startswith("permission-")}

    assert allowed == {"permission-statuses": "write"}
    assert (
        judge["env"]["STATUS_TOKEN"] == f"${{{{ steps.{mint['id']}.outputs.token }}}}"
    )
    assert workflow["permissions"]["statuses"] == "read"


def test_a_pull_request_moved_to_main_is_judged_like_any_other() -> None:
    """With no status at all, a job of the stranger's own could take its name."""
    on = _workflow("sensitive-files.yml")[True]["pull_request_target"]

    assert "edited" in on["types"]
    assert "branches" not in on
