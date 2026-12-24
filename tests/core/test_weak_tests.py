"""This suite's own weak tests, by the rules a generated project's are read
by (``scripts/weak_tests.py``): said, and never in the way."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts/weak_tests.py"
KNOWN = """
def test_health(client):
    assert client.get("/health").status_code in [200, 503]
"""
ADDED = """
def test_adds(run):
    assert "redis" in run("add") or "added" in run("add")
"""


def _git(root: Path, *args: str) -> None:
    who = ["-c", "user.name=a", "-c", "user.email=a@b.c"]
    subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True)


def _said(root: Path, *args: str, **env: str) -> list[str]:
    """What it prints; a finding is never a failure."""
    outside = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    done = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=root,
        env=outside | env,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()


def _places(said: list[str]) -> list[str]:
    return [line.partition(" ")[0] for line in said if line.startswith("tests/")]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A weak test on the base, and another added since."""
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_core.py").write_text(KNOWN)
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "base")
    (tests / "test_core.py").write_text(f"import os\n{KNOWN}\n{ADDED}")
    (tests / "test_new.py").write_text(ADDED)
    return tmp_path


def test_every_weak_test_is_listed_and_counted(repo: Path) -> None:
    said = _said(repo)

    assert _places(said) == [
        "tests/test_core.py:4:",
        "tests/test_core.py:8:",
        "tests/test_new.py:3:",
    ]
    assert said[-1] == "3 weak of 3 tests: 2 one-wording, 1 one-outcome"


def test_a_change_hears_only_of_its_own(repo: Path) -> None:
    """The known one moved down a line, and is still known."""
    _git(repo, "add", ".")

    said = _said(repo, "--since", "HEAD")

    assert _places(said) == ["tests/test_core.py:8:", "tests/test_new.py:3:"]


def test_the_test_added_is_the_one_named(repo: Path) -> None:
    """A third like two others makes a table of them; a fourth above them
    is new, and they are not."""
    alike = "def test_{0}():\n    assert tag('{0}') == '{0}!'\n\n\n"
    table = repo / "tests/test_tag.py"
    table.write_text("".join(map(alike.format, "abc")))
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "a table")
    table.write_text("".join(map(alike.format, "dabc")))

    said = _said(repo, "--since", "HEAD")

    assert _places(said) == ["tests/test_tag.py:1:"]


def test_on_a_pull_request_it_is_a_warning_on_the_line(repo: Path) -> None:
    _git(repo, "add", ".")

    said = _said(repo, "--since", "HEAD", GITHUB_ACTIONS="true")

    assert said[0].startswith("::warning file=tests/test_core.py,line=8,title=")
    assert "::tests/test_core.py:8 one-wording: " in said[0]
