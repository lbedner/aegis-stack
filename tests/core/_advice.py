"""Runs one of the scripts that advise on a change (``scripts/``)."""

import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).parents[2] / "scripts"


def said(script: str, root: Path, *args: str, **env: str) -> list[str]:
    """What it prints, run from ``root``; a finding is never a failure."""
    outside = {k: v for k, v in os.environ.items() if k != "GITHUB_ACTIONS"}
    done = subprocess.run(
        [sys.executable, str(SCRIPTS / f"{script}.py"), *args],
        cwd=root,
        env=outside | env,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()
