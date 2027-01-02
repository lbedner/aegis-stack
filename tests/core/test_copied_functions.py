"""Functions written twice (``scripts/copied_functions.py``): said, and never
in the way."""

from pathlib import Path

import pytest

from tests._files import write_tree
from tests._git import git
from tests._git import repo as committed
from tests.core._advice import said as script_said

KNOWN = """
def total(rows, start):
    kept = [row for row in rows if row.day >= start]
    found = sum(row.cents for row in kept)
    return round(found / 100, 2)
"""
# The same work under other names, in an app's template.
COPY = '''
{% if include_finance %}
def spent(entries, since):
    """What was spent."""
    chosen = [e for e in entries if e.day >= since]
    amount = sum(e.cents for e in chosen)
    return round(amount / 100, 2)
{% endif %}
'''
OTHER = KNOWN.replace("row.cents", "row.points")
APP = "aegis/templates/app/spending.py.jinja"


def _said(root: Path, *args: str, **env: str) -> list[str]:
    git(root, "add", ".")
    return script_said("copied_functions", root, *args, **env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    committed(tmp_path, {"aegis/money.py": KNOWN})
    return tmp_path


def test_a_copy_under_other_names_is_said_with_where_the_first_is(repo: Path) -> None:
    write_tree(repo, {APP: COPY})

    assert _said(repo, "--since", "HEAD") == [
        f"{APP}:3: `spent` is the same code as `total` (aegis/money.py:2)",
        "1 copied function",
    ]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({APP: OTHER}, id="other work"),
        pytest.param({APP: "def total(rows):\n    return rows\n"}, id="too small"),
        pytest.param({"aegis/app/stack_menu/a.py": KNOWN}, id="written by make parts"),
        pytest.param({APP: KNOWN, "aegis/money.py": ""}, id="moved"),
        pytest.param({"aegis/money.py": f"import os\n{KNOWN}"}, id="only lower down"),
        pytest.param(
            {
                "aegis/money.py": "",
                APP: f"{{% if a %}}{KNOWN}{{% else %}}{KNOWN}{{% endif %}}",
            },
            id="either side of a condition",
        ),
    ],
)
def test_what_is_not_a_copy(repo: Path, change: dict[str, str]) -> None:
    write_tree(repo, change)

    assert _said(repo, "--since", "HEAD") == ["0 copied functions"]


def test_the_copy_added_is_the_one_named(repo: Path) -> None:
    """Both files changed, and the first was there before."""
    write_tree(repo, {"aegis/money.py": f"import os\n{KNOWN}", APP: COPY})

    [said, _] = _said(repo, "--since", "HEAD")

    assert said.startswith(f"{APP}:3: `spent` is the same code as `total`")


def test_a_copy_already_there_is_only_in_the_whole_list(repo: Path) -> None:
    write_tree(repo, {APP: COPY})
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "a copy")
    write_tree(repo, {APP: f"\n{COPY}"})

    assert _said(repo, "--since", "HEAD") == ["0 copied functions"]
    assert _said(repo)[-1] == "1 copied function"


def test_a_file_it_cannot_read_is_named(repo: Path) -> None:
    write_tree(repo, {APP: "def broken(:\n"})

    assert _said(repo) == [f"not read: {APP}", "0 copied functions"]


def test_on_a_pull_request_it_is_a_warning_on_the_line(repo: Path) -> None:
    write_tree(repo, {APP: COPY})

    said = _said(repo, "--since", "HEAD", GITHUB_ACTIONS="true")

    assert said[0].startswith(f"::warning file={APP},line=3,title=")
