"""The generated project's tests that skip with no browser, Redis or Postgres
run in one job (live-services.yml), which fails on a skip. A test file missing
from it would go back to never running."""

import re

from aegis.core.component_files import PROJECT_SLUG_PLACEHOLDER, get_template_path
from tests.core.test_workflow_checkout import _workflow

PROJECT = get_template_path() / PROJECT_SLUG_PLACEHOLDER
# What a test file says when it needs one of the three.
NEEDS = re.compile(r"live_browser\(|\bstore: ErrorStore|TEST_POSTGRES_URL")
WORKFLOW = "live-services.yml"


def _needing() -> set[str]:
    return {
        str(path.relative_to(PROJECT))
        for path in (PROJECT / "tests").rglob("test_*")
        if path.suffix in {".py", ".jinja"} and NEEDS.search(path.read_text())
    }


def test_every_test_that_needs_one_runs_there() -> None:
    (job,) = _workflow(WORKFLOW)["jobs"].values()

    assert set(job["env"]["TESTS"].split()) == {
        test.removesuffix(".jinja") for test in _needing()
    }


def test_a_pull_request_that_changes_one_runs_them() -> None:
    paths = _workflow(WORKFLOW)[True]["pull_request"]["paths"]

    assert {f"**/{test}" for test in _needing()} <= set(paths)
