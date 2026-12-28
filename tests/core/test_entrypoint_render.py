"""Every long-running process in dev reloads when its code changes.

The webserver reloads, so a stale worker is invisible: the dashboard shows
the fix landing while the worker keeps executing whatever it imported at
boot. That gap has cost real debugging time, so it is pinned here per
backend rather than left to whichever branch someone last touched.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from tests.core._compose import entrypoint_calls, render

# The app's own supervisor over watchfiles. watchfiles' CLI restarts its
# command only on a change: one killed (out of memory) left the CLI as the
# container's main process with nothing under it.
RELOADER = "python -m app.entrypoints.reloading /code/app"
SCHEDULER = "python -m app.entrypoints.scheduler"
# Not arq's own CLI: it needs a running loop, a RuntimeError on Python 3.14,
# and its watch flag re-runs the worker without importing anything again.
# Both branches run one entrypoint, as a command only dev runs is a command
# only dev has tested.
ARQ = "python -m app.entrypoints.worker system"
TASKIQ = "taskiq worker app.components.worker.queues.system:broker --workers"
DRAMATIQ = (
    "dramatiq app.components.worker.broker app.components.worker.queues.system"
    " --queues system --processes 2 --threads"
)


DEV = {"APP_ENV": "dev"}


def _runs(tmp_path: Path, role: list[str], env: dict[str, str], **ctx: object) -> str:
    """The command the entrypoint ends in. The stand-in for a queue's
    concurrency answers nothing, so that option has no value."""
    last = entrypoint_calls(tmp_path, role, env, **ctx)[-1]
    return " ".join(f"{last['cmd']} {last['args']}".split())


@pytest.mark.parametrize(
    ("env", "reloads"),
    [
        (DEV, True),
        ({"WORKER_WATCH": "true"}, True),
        ({}, False),
        # The meetings worker: its jobs are calls an hour long, and a
        # reload on every edit would end them.
        (DEV | {"WORKER_WATCH": "false"}, False),
    ],
)
@pytest.mark.parametrize(
    ("backend", "plain", "reloading"),
    [
        ("arq", ARQ, f"{RELOADER} {ARQ}"),
        # One process in dev: the forkserver of several keeps old modules.
        (
            "taskiq",
            f"{TASKIQ} 2 --max-async-tasks",
            f"{RELOADER} {TASKIQ} 1 --max-async-tasks",
        ),
        ("dramatiq", DRAMATIQ, f"{DRAMATIQ} --watch /code/app"),
    ],
    ids=["arq", "taskiq", "dramatiq"],
)
def test_what_a_worker_runs(
    tmp_path: Path,
    backend: str,
    plain: str,
    reloading: str,
    env: dict[str, str],
    reloads: bool,
) -> None:
    answers = {"include_worker": True, "worker_backend": backend}
    ran = _runs(tmp_path, ["worker", "system"], env, **answers)
    assert ran == (reloading if reloads else plain)


@pytest.mark.parametrize(
    ("env", "command"),
    [
        (DEV, f"{RELOADER} {SCHEDULER}"),
        ({"SCHEDULER_WATCH": "true"}, f"{RELOADER} {SCHEDULER}"),
        ({}, SCHEDULER),
    ],
)
def test_what_the_scheduler_runs(
    tmp_path: Path, env: dict[str, str], command: str
) -> None:
    assert _runs(tmp_path, ["scheduler"], env, include_scheduler=True) == command


@pytest.mark.parametrize(
    ("marker", "env", "in_container"),
    [
        (".dockerenv", {}, True),
        ("run/.containerenv", {}, True),  # podman's
        (None, {"DOCKER_CONTAINER": "true"}, True),
        (None, {"USER": "root"}, True),
        (None, {}, False),
    ],
)
def test_a_container_is_known_by_the_file_its_runtime_writes(
    tmp_path: Path, marker: str | None, env: dict[str, str], in_container: bool
) -> None:
    """The variable alone, which each compose service has to remember, had
    the dev ``build-static-watcher`` run uv against ``/code/.venv``: the
    HOST's venv, through the bind mount, rebuilt with a Linux interpreter.
    ``$USER`` is unset in Docker."""
    if marker:
        (tmp_path / marker).parent.mkdir(exist_ok=True)
        (tmp_path / marker).touch()
    script = render("scripts/entrypoint.sh.jinja")
    start = script.index("\nif ") + 1
    condition = script[start : script.index("; then", start)]
    condition = condition.replace("-f /", f"-f {tmp_path}/")
    done = subprocess.run(
        ["bash", "-c", f"{condition}; then exit 0; else exit 1; fi"],
        env={"PATH": os.environ["PATH"], **env},
        check=False,
    )
    assert done.returncode == (0 if in_container else 1)
