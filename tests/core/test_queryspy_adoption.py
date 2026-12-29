"""N+1 queries are caught by running a project's tests, under ``queryspy``.

It watches the ORM, so it comes with a database, and with the dev tools only.
"""

import json
from pathlib import Path

import pytest

from aegis.core.components import COMPONENTS
from tests.core._compose import pyproject, render
from tests.core._templates import PROJECT

ROOT = Path(__file__).parents[2]
BASELINE = ROOT / "tests/fixtures/queryspy-baseline.json"
STRICT = "--queryspy-strict --queryspy-baseline .queryspy-baseline.json"


@pytest.mark.parametrize(
    ("file", "says"),
    [
        ("Makefile.jinja", "check-queries:"),
        # Windows has no make: every target has a poe twin.
        ("pyproject.toml.jinja", "[tool.poe.tasks.check-queries]"),
        (".github/workflows/ci.yml.jinja", STRICT),
    ],
)
def test_the_gate_comes_with_a_database(file: str, says: str) -> None:
    assert says in render(file, include_database=True)
    assert "queryspy" not in render(file, include_database=False)
    assert "check-queries" not in render(file, include_database=False)


def test_it_is_a_dev_tool_that_does_nothing_until_asked() -> None:
    """A plain ``pytest`` is as it was. Its baseline was recorded with loops
    of ORM statements alone, so only those are looked for."""
    config = pyproject(include_database=True)
    assert not any("queryspy" in each for each in config["project"]["dependencies"])
    assert any("queryspy" in str(each) for each in config["dependency-groups"]["dev"])
    options = config["tool"]["pytest"]["ini_options"]
    assert {k: v for k, v in options.items() if "queryspy" in k} == {
        "queryspy_orm_only": True
    }
    assert "queryspy" not in options["addopts"]


def test_the_stack_matrix_is_held_to_the_same_baseline() -> None:
    """One file in two places; the script that writes it writes both."""
    assert ".queryspy-baseline.json" in COMPONENTS["database"].files.primary
    shipped = PROJECT / ".queryspy-baseline.json"
    assert shipped.read_text() == BASELINE.read_text()
    assert "--queryspy-strict" in (ROOT / "tests/cli/test_utils.py").read_text()


def test_no_column_loaded_on_its_own_in_app_code_is_let_by() -> None:
    """It was one habit, ``refresh()`` after a write, and was fixed. A test
    that reads again a row a service changed is right to."""
    entries = json.loads(BASELINE.read_text())["entries"]
    assert [
        entry
        for entry in entries
        if entry["kind"] == "column_load" and entry["file"].startswith("app/")
    ] == []
