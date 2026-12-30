"""``aegis deploy --rolling``: the site stays up while the new version comes
in, and a step that fails leaves the old one serving.

What decides that is the order things happen on the server, so the swap and
the drain run against a stand-in for its containers.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Iterable
from itertools import repeat
from pathlib import Path
from typing import Any

import pytest
import typer

from aegis.commands import deploy as deploy_mod
from aegis.commands.deploy import (
    ROLLING_PAUSE_KEY,
    _rolling_health_verdict,
    _rolling_inspect_health_command,
    _rolling_new_services,
    _rolling_scale_command,
    _rolling_swap_webserver,
    _rolling_wait_for_drain,
)

from ._remote import answering, done


class Webservers:
    """The server's webserver containers, as compose and docker have them.

    A new one answers ``health`` with each of ``says``. ``started`` is how
    many come of asking for one more; None, compose refuses. ``down`` says
    whether nothing healthy was serving at any moment."""

    def __init__(
        self, says: Iterable[str], *, old: int = 1, started: int | None = 1
    ) -> None:
        self.health = {f"old{n}": "healthy" for n in range(old)}
        self.says = iter(says)
        self.started = started
        self.down = False

    def __call__(
        self, host: str, user: str, command: str
    ) -> subprocess.CompletedProcess[str]:
        out = ""
        if scale := re.search(r"--scale webserver=(\d+)", command):
            missing = int(scale[1]) - len(self.health)
            assert missing >= 0, "compose would choose which one goes"
            if missing and self.started is None:
                return done(code=1)
            for n in range(self.started or 0 if missing else 0):
                self.health[f"new{n}"] = "starting"
        elif "ps -q webserver" in command:
            out = "\n".join(self.health)
        elif "docker inspect" in command:
            out = self.health[command.split()[-1]] = next(self.says)
        elif removed := re.search(r"docker rm -f (\S+)", command):
            del self.health[removed[1]]
        else:
            raise AssertionError(command)
        self.down |= "healthy" not in self.health.values()
        return done(out)


OLD, NEW = ["old0"], ["new0"]


@pytest.mark.parametrize(
    ("server", "swapped", "serving"),
    [
        pytest.param(
            Webservers(["starting", "starting", "healthy"]), True, NEW, id="healthy"
        ),
        pytest.param(Webservers(["healthy"], old=2), True, NEW, id="two old ones"),
        pytest.param(Webservers(["starting", "unhealthy"]), False, OLD, id="unhealthy"),
        pytest.param(Webservers(["exited"]), False, OLD, id="exited"),
        pytest.param(Webservers(repeat("starting")), False, OLD, id="never settles"),
        pytest.param(Webservers([], started=None), False, OLD, id="not started"),
        pytest.param(Webservers([], started=0), False, OLD, id="none came"),
        pytest.param(Webservers([], started=2), False, OLD, id="which one is new"),
        pytest.param(Webservers([], old=0), False, [], id="nothing to swap"),
    ],
)
def test_the_old_webserver_goes_only_once_the_new_one_is_healthy(
    monkeypatch: pytest.MonkeyPatch,
    server: Webservers,
    swapped: bool,
    serving: list[str],
) -> None:
    clock = iter(range(1000))
    monkeypatch.setattr(deploy_mod.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(deploy_mod.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(deploy_mod, "_run_remote", server)
    monkeypatch.setattr(deploy_mod, "_run_remote_capture", server)

    assert _rolling_swap_webserver("h", "u", "/srv/app", 60) is swapped

    assert list(server.health) == serving
    assert server.down is (serving == [])


REDIS = """\
#!/bin/sh
read -r left < busy
[ "$left" -gt 0 ] || exit 0
echo $((left - 1)) > busy
printf 'worker:system:1:busy\\r\\n'
"""


@pytest.mark.parametrize(
    ("busy", "seconds", "drained"), [(0, 0, True), (2, 60, True), (1000, 0, False)]
)
def test_workers_are_waited_for_until_none_is_busy_or_time_is_up(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    busy: int,
    seconds: int,
    drained: bool,
) -> None:
    """The script run for real, ``docker`` answering as Redis would for
    workers busy that many times it is asked."""
    docker = tmp_path / "docker"
    docker.write_text(REDIS)
    docker.chmod(0o755)
    (tmp_path / "busy").write_text(f"{busy}\n")
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setattr(deploy_mod, "ROLLING_DRAIN_POLL_SECONDS", 0)
    monkeypatch.setattr(
        deploy_mod,
        "_run_remote",
        lambda _host, _user, command: subprocess.run(["bash", "-c", command]),
    )

    assert _rolling_wait_for_drain("h", "u", str(tmp_path), seconds) is drained


def test_a_new_replica_starts_beside_the_old_one_and_touches_nothing_else() -> None:
    assert _rolling_scale_command("/srv/my app", 2) == (
        "cd '/srv/my app' && docker compose"
        " -f docker-compose.yml -f docker-compose.prod.yml"
        " up -d --no-deps --no-recreate --scale webserver=2 webserver"
    )


def test_health_is_the_containers_own_or_its_state_where_it_has_none() -> None:
    command = _rolling_inspect_health_command("weird id")
    assert ".State.Health.Status" in command and ".State.Status" in command
    assert command.endswith(" 'weird id'")


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("healthy", "healthy"),
        ('"healthy"', "healthy"),
        ("running", "healthy"),
        ("unhealthy", "unhealthy"),
        ("exited", "unhealthy"),
        ("dead", "unhealthy"),
        ("starting", "starting"),
        ("created", "starting"),
        ("", "starting"),
        ("<no value>", "starting"),
    ],
)
def test_rolling_health_verdict_maps_status(raw: str, expected: str) -> None:
    """Only an explicit verdict rolls back: anything still settling is asked
    again, so a slow boot is never taken for a failed one."""
    assert _rolling_health_verdict(raw) == expected


@pytest.mark.parametrize(("code", "new"), [(0, ["socket-proxy"]), (1, [])])
def test_a_service_the_release_added_is_one_with_no_container(
    monkeypatch: pytest.MonkeyPatch, code: int, new: list[str]
) -> None:
    """``--all`` counts the one-shot that already ran (migrate): it must not
    run again."""
    listed = {
        "--profile prod config --services": "webserver\nsocket-proxy\nmigrate\n",
        " ps --services --all": "webserver\nmigrate\n",
    }
    monkeypatch.setattr(
        deploy_mod,
        "_run_remote_capture",
        lambda _host, _user, command: done(
            next(out for asked, out in listed.items() if command.endswith(asked)), code
        ),
    )

    assert _rolling_new_services("h", "u", "/srv/app") == new


SET_PAUSE = f"SET {ROLLING_PAUSE_KEY} 1"
CLEAR_PAUSE = f"DEL {ROLLING_PAUSE_KEY}"
BUSY = "worker:*:busy"
RESTART = "--force-recreate --no-deps scheduler worker-system"
START_NEW = "up -d --no-deps socket-proxy"


def _roll(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: str = "", **kwargs: Any
) -> tuple[list[str], bool]:
    """What a rolling deploy sends the server, and whether it finished. The
    step whose command holds ``fail`` fails; ``swap`` is the webserver's."""
    calls = answering(monkeypatch, *([fail] if fail else []))

    def ssh(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        calls.append(argv[-1])
        return done()

    def swap(*_: Any) -> bool:
        calls.append("swap")
        return fail != "swap"

    monkeypatch.setattr(deploy_mod.subprocess, "run", ssh)
    for name, answer in {
        "_sync_tree": 0,
        "_upload_env": "build1",
        "_rolling_running_services": {"webserver", "scheduler", "worker-system"},
        "_rolling_new_services": ["socket-proxy"],
        "_record_deploy": None,
        "_prune_docker": None,
    }.items():
        monkeypatch.setattr(deploy_mod, name, lambda *_, _is=answer, **__: _is)
    monkeypatch.setattr(deploy_mod, "_rolling_swap_webserver", swap)
    if "backup" in kwargs:
        kwargs["backup"] = lambda: calls.append("backup") or "2026-10-21_000000"
    try:
        deploy_mod._run_rolling_deploy(
            "h",
            "u",
            "/srv/app",
            tmp_path,
            build=True,
            health_check=False,
            health_cfg={},
            health_command="",
            drain_timeout=1,
            rollout_timeout=1,
            keep=[],
            **kwargs,
        )
    except typer.Exit:
        return calls, False
    return calls, True


def _order(calls: list[str], *marks: str) -> list[str]:
    """The ``marks`` found, in the order the server got them."""
    return [mark for call in calls for mark in marks if mark in call]


def test_a_rolling_deploy_goes_in_the_one_safe_order(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backup before anything changes, the database brought up to the new
    code before anything restarts on it (aegis-stack#1789), the workers let
    finish before they restart."""
    calls, finished = _roll(tmp_path, monkeypatch, backup=True)

    steps = [
        "backup",
        " build webserver",
        "run --rm --no-deps --entrypoint python webserver -c",
        SET_PAUSE,
        BUSY,
        RESTART,
        "swap",
        START_NEW,
        CLEAR_PAUSE,
    ]
    assert finished
    assert _order(calls, *steps) == steps


@pytest.mark.parametrize(
    ("fail", "after"),
    [
        # The old code keeps serving: nothing has been swapped.
        (" build webserver", []),
        ("run --rm", []),
        (BUSY, [SET_PAUSE, CLEAR_PAUSE]),
        (RESTART, [SET_PAUSE, RESTART, CLEAR_PAUSE]),
        ("swap", [SET_PAUSE, RESTART, "swap", CLEAR_PAUSE]),
        (START_NEW, [SET_PAUSE, RESTART, "swap", START_NEW, CLEAR_PAUSE]),
    ],
)
def test_a_step_that_fails_is_the_last_and_the_queue_is_not_left_paused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fail: str, after: list[str]
) -> None:
    """Left paused, the workers would take no job until someone noticed."""
    calls, finished = _roll(tmp_path, monkeypatch, fail)

    assert not finished
    steps = (SET_PAUSE, RESTART, "swap", START_NEW, CLEAR_PAUSE)
    assert _order(calls, *steps) == after


def test_a_queue_that_cannot_be_paused_is_not_waited_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls, finished = _roll(tmp_path, monkeypatch, SET_PAUSE)

    assert finished
    assert _order(calls, BUSY, RESTART, "swap") == [RESTART, "swap"]


def _boot_step(root: Path, gaps: str | None) -> int:
    """Run ``ROLLING_MIGRATE`` against a project whose boot module reports
    ``gaps`` (None: a project without one); its exit code."""
    if gaps is not None:
        module = root / "app/components/backend/startup"
        module.mkdir(parents=True)
        for part in (
            root / "app",
            root / "app/components",
            root / "app/components/backend",
            module,
        ):
            (part / "__init__.py").touch()
        (module / "database_init.py").write_text(
            "async def startup_database_init() -> None: ...\n"
            f"def schema_gaps() -> dict: return {gaps}\n"
        )
    return subprocess.run(
        [sys.executable, "-c", deploy_mod.ROLLING_MIGRATE],
        cwd=root,
        env={"PYTHONPATH": str(root)},
        capture_output=True,
    ).returncode


@pytest.mark.parametrize(
    ("gaps", "code"),
    [(None, 0), ("{}", 0), ("{'ledger': {'payee_key'}}", 1)],
)
def test_the_boot_step_fails_when_the_database_lacks_what_the_code_reads(
    tmp_path: Path, gaps: str | None, code: int
) -> None:
    """The boot step logs a failed migration and carries on, as a boot
    must; the rolling deploy asks ``schema_gaps`` after it, and stops."""
    assert _boot_step(tmp_path, gaps) == code
