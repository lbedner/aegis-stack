"""What the scripts that advise on a change share (``weak_tests.py``,
``copied_functions.py``): what it touched, and how a finding is said."""

import os
import subprocess
import sys
from pathlib import Path

TEMPLATE = Path(__file__).parents[1] / (
    "aegis/templates/copier-aegis-project/{{ project_slug }}"
)
sys.path.insert(0, str(TEMPLATE))

from app.core.workflow_command import (  # noqa: E402  # ty: ignore[unresolved-import]
    workflow_command,
)


def git(*args: str) -> str | None:
    """What ``git`` says; None where it has no answer (a file not there)."""
    done = subprocess.run(["git", *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def changed(since: str, *under: str) -> list[str]:
    """The files changed since a commit; a moved one is there under both names."""
    names = git("diff", "--name-only", "--no-renames", "-z", since, "--", *under)
    if names is None:
        raise SystemExit(f"git has no {since} to compare with")
    return names.split("\0")[:-1]


def finding(path: str, line: int, title: str, said: str) -> str:
    """A warning on its line of the pull request, or a line of text."""
    if os.environ.get("GITHUB_ACTIONS"):
        return workflow_command("warning", path, line, title, said)
    return f"{path}:{line}: {said}"
