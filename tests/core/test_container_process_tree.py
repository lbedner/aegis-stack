"""In a container, each role's program runs directly, not under ``uv run``.

The image is synced at build time, yet every app container started as
``uv run entrypoint.sh`` wrapping ``uv run <program>``: two idle ``uv``
processes per container, a lock check each on every start, and - for the
webserver, whose branch had no ``exec`` - a bash in between, so ``docker
stop`` killed it by signal (exit 143) before its shutdown hooks ran.

These run the rendered entrypoint under bash with stub commands on PATH that
record who called them and from which process: the program a role ends up
running must be the entrypoint's own process (``exec``), and ``uv`` may run
only as the one-off dev ``uv sync``, never as a resident parent.
"""

import json
from pathlib import Path

import pytest

from tests.core._compose import app_services, compose, entrypoint_calls, render


@pytest.mark.parametrize(
    ("env", "syncs"),
    [
        ({}, []),
        # ``uv add`` on the host lands on a restart.
        ({"APP_ENV": "dev"}, ["sync"]),
    ],
)
@pytest.mark.parametrize(
    ("role", "backend", "program"),
    [
        (["webserver"], None, "python"),
        (["scheduler"], None, "python"),
        (["worker", "system"], "arq", "python"),
        (["worker", "system"], "taskiq", "taskiq"),
        (["worker", "system"], "dramatiq", "dramatiq"),
    ],
)
def test_the_program_takes_the_entrypoints_place(
    tmp_path: Path,
    role: list[str],
    backend: str | None,
    program: str,
    env: dict[str, str],
    syncs: list[str],
) -> None:
    answers = {"include_worker": True, "include_scheduler": True}
    answers |= {"worker_backend": backend} if backend else {}

    calls = entrypoint_calls(tmp_path, role, env, **answers)

    uv = [call for call in calls if call["cmd"] == "uv"]
    assert [call["args"].split()[0] for call in uv] == syncs
    assert not any(call["exec"] for call in uv)
    # In dev a reloader of ours may be over it.
    assert calls[-1]["cmd"] in ({program, "python"} if env else {program})
    assert calls[-1]["exec"]


def test_the_image_runs_the_entrypoint_directly() -> None:
    lines = render("Dockerfile.jinja").splitlines()
    [entrypoint] = [line for line in lines if line.startswith("ENTRYPOINT")]
    assert json.loads(entrypoint.removeprefix("ENTRYPOINT"))[0] != "uv"


def test_every_app_container_has_an_init() -> None:
    """Whatever is PID 1 must reap the orphans granian, taskiq and dramatiq
    leave behind, and pass signals on; the program itself does neither."""
    answers = {"include_worker": True, "include_scheduler": True, "include_redis": True}
    services = app_services(compose(**answers))
    assert {"scheduler", "worker-system"} <= services.keys()
    assert all(each["init"] is True for each in services.values())
