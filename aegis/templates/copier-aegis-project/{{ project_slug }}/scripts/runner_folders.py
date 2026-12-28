"""The folders the dev stack's runner works in, handed to its container by
``make serve`` at the paths they have on this machine.

Its repository, that one's worktrees, and any other ``RUNNER_FOLDERS``
names, from its own env file, which compose does not read for a mount; and
the agent's own folder and git's settings. Never the whole home: Docker
follows every change under what it mounts, and macOS's file-event service
grew with a home's until the machine was out of memory."""

from __future__ import annotations

from collections.abc import Iterator
import json
import os
from pathlib import Path
import subprocess
from typing import Any

from dotenv import dotenv_values

# Read in the order compose does; the first is a meetings stack's from
# before the runner was a component.
_ENV_FILES = (".env.meetings-runner", ".env.runner")
_COMPOSE_FILE = Path(".runner-folders.yml")


def _folder(name: str, *, made: bool = False) -> Path | None:
    """The folder ``name`` says, ``made`` if it is not there. One that
    cannot be mounted is said and left out: compose would start nothing."""
    folder = Path(name).expanduser()
    why = "" if folder.is_absolute() else "not a full path"
    if made and not why:
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            why = str(exc)
    if why or not folder.is_dir():
        print(f"The runner is not given {name}: {why or 'no such folder'}")
        return None
    return folder


def _history(folder: Path) -> Path | None:
    """Where a repository's history is when it is outside ``folder``: for
    one that is itself a worktree. git answers nothing without it."""
    said = subprocess.run(
        ["git", "-C", str(folder), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
    )
    if said.returncode:  # no repository
        return None
    history = (folder / said.stdout.strip()).resolve()
    return None if history.is_relative_to(folder) else history


def _named(env: dict[str, str | None]) -> Iterator[Path | None]:
    """The folders ``env`` names, each with its history."""
    repo = env.get("RUNNER_REPO") or env.get("MEETINGS_RUNNER_REPO")
    others = (env.get("RUNNER_FOLDERS") or "").split(",")
    for name in filter(None, [repo, *map(str.strip, others)]):
        if folder := _folder(name):
            yield folder
            yield _history(folder)
            if name == repo:  # ``Runner.home``
                kept = env.get("RUNNER_WORKTREES") or f"{folder}-worktrees"
                yield _folder(kept, made=True)


def _mounts() -> list[dict[str, Any]]:
    """Each at its own path; none, for a runner nobody set up."""
    env: dict[str, str | None] = {}
    for file in _ENV_FILES:
        env |= dotenv_values(file)
    if not env:
        return []
    home = Path.home()
    folders = [*_named(env), _folder(str(home / ".claude"), made=True)]
    mounts = [
        {"type": "bind", "source": str(folder), "target": str(folder)}
        for folder in dict.fromkeys(filter(None, folders))
    ]
    # Who commits, and how: the agent's git reads them, and changes neither.
    for settings in (home / ".gitconfig", home / ".config" / "git"):
        if settings.exists():
            path = str(settings)
            mounts.append(
                {"type": "bind", "source": path, "target": path, "read_only": True}
            )
    return mounts


def compose_args() -> list[str]:
    """What adds them to a ``docker compose`` command: a file of their
    mounts, written afresh."""
    if os.name == "nt" or not (mounts := _mounts()):  # no container path
        return []
    services = {"runner": {"volumes": mounts}}
    _COMPOSE_FILE.write_text(json.dumps({"services": services}, indent=2) + "\n")
    return ["-f", str(_COMPOSE_FILE)]
