"""Running git in a test's own repository."""

import subprocess
from pathlib import Path

from tests._files import write_tree


def git(repo: Path, *args: str) -> str:
    """What ``git args`` prints in ``repo``. The committer is the one
    ``tests/conftest.py`` puts in the environment, never the machine's."""
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.rstrip()


def repo(path: Path, files: dict[str, str] | None = None) -> Path:
    """``path`` as a repository, what is in it and ``files`` committed."""
    write_tree(path, files or {})
    git(path, "init", "-q")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "first")
    return path
