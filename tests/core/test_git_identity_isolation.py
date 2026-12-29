"""The test run must not touch the machine's git configuration (#1065)."""

import os
from pathlib import Path

from tests._git import git, repo
from tests.conftest import pytest_configure


def test_the_run_writes_no_global_git_config(tmp_path: Path) -> None:
    """It once wrote user.name there, and the developer's own commits were by
    "Aegis Test" from then on."""
    config, before = tmp_path / "gitconfig", dict(os.environ)
    os.environ["GIT_CONFIG_GLOBAL"] = str(config)
    try:
        pytest_configure(None)
    finally:
        os.environ.clear()
        os.environ.update(before)
    assert not config.exists()


def test_a_commit_is_by_the_identity_in_the_environment(tmp_path: Path) -> None:
    """Git refuses one with none, which is why it was written."""
    repo(tmp_path, {"f.txt": "x"})
    who = git(tmp_path, "log", "-1", "--format=%an <%ae>")
    assert who == "Aegis Test <test@aegis-stack.dev>"
