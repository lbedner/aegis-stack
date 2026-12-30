"""Dev auto-reload: a restart on a change under the app package, and a new
process when the one it ran was killed. ``app.entrypoints.reloading``
supervises the scheduler and the arq and taskiq workers, ``webserver`` its
own (uvicorn's reload supervisor).

watchfiles' CLI and uvicorn's supervisor restart only on a change: one killed
(out of memory) left the supervisor running as the container's main process
with nothing under it, the container never restarted, no job run and every
request hung.
"""

from pathlib import Path
from signal import SIGINT
from types import SimpleNamespace
from typing import Any

import pytest
from uvicorn.supervisors import ChangeReload

from app.core.config import settings
from app.entrypoints import reloading, webserver


class Process:
    """A started command: ``ended`` is what ``poll`` answers."""

    def __init__(self, command: list[str]) -> None:
        self.command = command
        self.ended: int | None = None
        self.signals: list[int] = []

    def poll(self) -> int | None:
        return self.ended

    def send_signal(self, number: int) -> None:
        self.signals.append(number)
        self.ended = -number

    def wait(self, timeout: float) -> int | None:
        return self.ended


def _started(monkeypatch: pytest.MonkeyPatch) -> list[Process]:
    started: list[Process] = []

    def popen(command: list[str], **_: Any) -> Process:
        started.append(Process(command))
        return started[-1]

    monkeypatch.setattr(reloading.subprocess, "Popen", popen)
    return started


def _tick(started: list[Process], ended: int | None) -> Any:
    """One tick with no change, the running process ``ended`` so by then
    (None: it keeps running)."""
    started[-1].ended = ended
    yield set()


# How a process ended, and whether a new one is started for it.
how_it_ended = pytest.mark.parametrize(
    ("ended", "replaced"),
    [
        (-9, True),  # killed (out of memory): a new one, now
        (None, False),  # still running
        # It exited itself (code that fails to import): a new one would
        # fail the same, in a loop. It waits for the change that fixes it.
        (3, False),
    ],
)


@how_it_ended
def test_a_killed_process_is_replaced(
    monkeypatch: pytest.MonkeyPatch, ended: int | None, replaced: bool
) -> None:
    started = _started(monkeypatch)

    reloading.supervise(["python", "-m", "job"], _tick(started, ended))

    assert len(started) == (2 if replaced else 1)
    assert started[0].command == ["python", "-m", "job"]


def test_a_change_restarts_it_and_the_end_stops_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = _started(monkeypatch)

    reloading.supervise(["job"], iter([{("modified", "app/x.py")}]))

    assert len(started) == 2
    assert started[0].signals == [SIGINT]  # asked to stop, as watchfiles did
    assert started[1].signals == [SIGINT]  # the supervisor stopping stops it


@pytest.mark.parametrize(
    ("exitcode", "cause"),
    [(-9, "likely out of memory"), (-15, "signal 15"), (0, None), (None, None)],
)
def test_killed_names_the_cause(exitcode: int | None, cause: str | None) -> None:
    assert reloading.killed(exitcode) == cause


@how_it_ended
def test_a_killed_webserver_process_is_replaced(
    monkeypatch: pytest.MonkeyPatch, ended: int | None, replaced: bool
) -> None:
    supervisor = webserver.Respawning.__new__(webserver.Respawning)
    supervisor.process = SimpleNamespace(exitcode=ended)
    restarted: list[bool] = []
    monkeypatch.setattr(supervisor, "restart", lambda: restarted.append(True))
    monkeypatch.setattr(ChangeReload, "should_restart", lambda self: None)

    assert supervisor.should_restart() is None  # no change: nothing to log
    assert restarted == [True] * replaced


def test_reload_is_scoped_to_the_app_package(monkeypatch: pytest.MonkeyPatch) -> None:
    """Unscoped, uvicorn watches the whole working directory, the host's
    ``.venv`` in it: a ``uv sync`` restarts the webserver in a storm."""
    configs: list[Any] = []

    class Supervisor:
        def __init__(self, config: Any, target: Any, sockets: Any) -> None:
            configs.append(config)

        def run(self) -> None:
            return None

    monkeypatch.setattr(webserver, "Respawning", Supervisor)
    monkeypatch.setattr(webserver.uvicorn.Config, "bind_socket", lambda self: None)
    monkeypatch.setattr(settings, "AUTO_RELOAD", True)

    webserver.main()

    assert configs and configs[0].reload is True
    assert [Path(d).name for d in configs[0].reload_dirs] == ["app"]
