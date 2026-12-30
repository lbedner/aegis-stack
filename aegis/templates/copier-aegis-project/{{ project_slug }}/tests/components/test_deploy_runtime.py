"""The Docker backend of ``app.core.runtime``, read through the socket proxy.

Driven by ``httpx.MockTransport`` with the Engine API's own shapes, so
no daemon is needed. Scoping is by the ``com.docker.compose.project``
label: another project's containers on the same host are never listed.
"""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta, timezone
import json
import os
import re
import socket
import tempfile
from typing import Any

import anyio
import httpx
import pytest

from app.components.deploy import docker
from app.components.deploy.docker import (
    BUILD_LABEL,
    DockerRuntime,
    exit_code,
    parse_status,
)
from app.components.deploy.docker_logs import LogDecoder, history, split_frames
from app.core import runtime
from app.core.runtime import RuntimeUnavailableError

PROJECT = "demo"


def _container(cid: str, service: str, project: str = PROJECT) -> dict[str, Any]:
    return {
        "Id": cid * 8,
        "Names": [f"/{project}-{service}-1"],
        "Image": f"{project}:latest",
        "ImageID": "sha256:" + "ab" * 32,
        "State": "running",
        "Status": "Up 5 hours (healthy)",
        "Created": 1_790_960_104,
        "Labels": {
            "com.docker.compose.project": project,
            "com.docker.compose.service": service,
            BUILD_LABEL: "abc1234",
        },
    }


# What Docker says when a container of this project runs out of memory.
OOM = {
    "Type": "container",
    "Action": "oom",
    "timeNano": 1_790_960_104_500_000_000,
    "Actor": {
        "ID": "a" * 64,
        "Attributes": {
            "name": f"{PROJECT}-webserver-1",
            "com.docker.compose.service": "webserver",
            "com.docker.compose.project": PROJECT,
        },
    },
}
INSPECT = re.compile(r"^(/v[\d.]+)?/containers/(?!json$)[^/]+/json$")


def _frame(stream: int, text: str) -> bytes:
    payload = text.encode()
    return bytes([stream, 0, 0, 0]) + len(payload).to_bytes(4, "big") + payload


STATS = {
    "cpu_stats": {
        "cpu_usage": {"total_usage": 3_000_000},
        "system_cpu_usage": 20_000_000,
        "online_cpus": 2,
    },
    "precpu_stats": {
        "cpu_usage": {"total_usage": 1_000_000},
        "system_cpu_usage": 10_000_000,
    },
    "memory_stats": {
        "usage": 120_000_000,
        "limit": 805_306_368,
        "stats": {"inactive_file": 20_000_000},
    },
    "networks": {
        "eth0": {"rx_bytes": 100, "tx_bytes": 50},
        "eth1": {"rx_bytes": 1, "tx_bytes": 2},
    },
    "blkio_stats": {
        "io_service_bytes_recursive": [
            {"op": "read", "value": 4096},
            {"op": "write", "value": 8192},
        ]
    },
    "pids_stats": {"current": 7},
}


class Docker:
    """The Engine API's answers, and what it was asked for them."""

    def __init__(self) -> None:
        self.asked: list[httpx.Request] = []
        # One-shot samples to answer with, in order (STATS once they run out).
        self.samples: list[dict[str, Any]] = []

    def params(self, path: str) -> dict[str, str]:
        """The query of the last request for a path ending so."""
        asked = [r for r in self.asked if r.url.path.endswith(path)]
        return dict(asked[-1].url.params)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.asked.append(request)
        if path == "/containers/json":
            filters = json.loads(request.url.params["filters"])
            if "id" in filters:
                return httpx.Response(200, json=[_container("a", "webserver")])
            assert filters == {"label": [f"com.docker.compose.project={PROJECT}"]}
            return httpx.Response(
                200,
                json=[_container("a", "webserver"), _container("b", "worker-system")],
            )
        if path.endswith("/stats"):
            return httpx.Response(
                200, json=self.samples.pop(0) if self.samples else STATS
            )
        if path.endswith("/logs"):
            body = _frame(
                1, '2026-10-02T20:45:39.5Z {"level": "error", "event": "boom"}\n'
            ) + _frame(2, "2026-10-02T20:45:40Z \x1b[31mred\x1b[0m\n")
            return httpx.Response(200, content=body)
        if path == "/system/df":
            return httpx.Response(
                200,
                json={
                    "Containers": [
                        {**_container("a", "webserver"), "SizeRw": 10},
                        {**_container("c", "web", project="other"), "SizeRw": 99},
                    ],
                    "Volumes": [
                        {
                            "Name": f"{PROJECT}_storage-data",
                            "Labels": {"com.docker.compose.project": PROJECT},
                            "UsageData": {"Size": 2048},
                        },
                        {"Name": "stranger", "Labels": None, "UsageData": {"Size": 1}},
                    ],
                },
            )
        if path == "/events":
            return httpx.Response(200, content=(json.dumps(OOM) + "\n").encode())
        if path == "/info":
            return httpx.Response(
                200,
                json={"NCPU": 4, "MemTotal": 8_000_000_000, "ServerVersion": "28.3.0"},
            )
        return httpx.Response(403, text="forbidden")


@pytest.fixture
def engine() -> Docker:
    return Docker()


def _runtime(
    answer: Callable[[httpx.Request], httpx.Response], project: str | None = PROJECT
) -> DockerRuntime:
    return DockerRuntime(project=project, transport=httpx.MockTransport(answer))


def test_frames_split_by_stream() -> None:
    frames, rest = split_frames(_frame(1, "out\n") + _frame(2, "err\n") + b"\x01\x00")
    assert frames == [("stdout", b"out\n"), ("stderr", b"err\n")]
    assert rest == b"\x01\x00"


async def test_services_group_this_projects_containers(engine: Docker) -> None:
    services = await _runtime(engine).services()
    assert [s.name for s in services] == ["webserver", "worker-system"]
    assert [s.page for s in services] == ["server", "worker"]
    instance = services[0].instances[0]
    assert instance.name == "demo-webserver-1"
    assert (instance.state, instance.health) == ("running", "healthy")
    # The list does not carry a restart count; only inspect does.
    assert instance.restarts is None
    assert instance.build == "abc1234"
    assert instance.uptime_seconds == pytest.approx(5 * 3600, abs=5)


@pytest.mark.parametrize(
    ("status", "uptime", "health"),
    [
        ("Up 5 hours (healthy)", 5 * 3600, "healthy"),
        ("Up 46 hours (unhealthy)", 46 * 3600, "unhealthy"),
        ("Up 3 seconds (health: starting)", 3, "starting"),
        ("Up About a minute", 60, None),
        ("Up About an hour", 3600, None),
        ("Up Less than a second", 0, None),
        ("Up 2 weeks", 14 * 86400, None),
        ("Exited (0) 3 minutes ago", None, None),
        ("Restarting (1) 5 seconds ago", None, None),
    ],
)
def test_status_gives_coarse_uptime_and_health(
    status: str, uptime: int | None, health: str | None
) -> None:
    assert parse_status(status) == (uptime, health)


async def test_no_code_path_inspects_a_container(
    engine: Docker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Inspect returns a container's whole Env and the proxy refuses it;
    discovery, listing, stats, logs, disk and host all do without it."""
    monkeypatch.setattr("socket.gethostname", lambda: "aaaaaaaaaaaa")
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    backend = _runtime(engine, project=None)
    await backend.services()
    await backend.stats("a")
    await backend.logs("a")
    _ = [line async for line in backend.follow("a")]
    await backend.disk()
    await backend.host()
    asked = [request.url.path for request in engine.asked]
    assert asked
    assert not [path for path in asked if INSPECT.match(path)], asked


async def test_the_project_comes_from_this_containers_own_listing(
    engine: Docker, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COMPOSE_PROJECT_NAME", raising=False)
    monkeypatch.setattr("socket.gethostname", lambda: "aaaaaaaaaaaa")
    backend = _runtime(engine, project=None)
    assert [s.name for s in await backend.services()] == ["webserver", "worker-system"]


async def test_stats_compute_cpu_and_memory_like_docker_stats(engine: Docker) -> None:
    stats = await _runtime(engine).stats("a")
    assert stats.cpu_percent == pytest.approx(40.0)
    assert stats.memory_used == 100_000_000
    assert stats.memory_limit == 805_306_368
    assert (stats.network_rx, stats.network_tx) == (101, 52)
    assert (stats.disk_read, stats.disk_write) == (4096, 8192)
    assert stats.cpus == 2  # what cpu_percent is out of: 100% a core
    assert stats.pids == 7


@pytest.mark.parametrize(
    ("status", "code"),
    [
        ("Exited (137) 3 minutes ago", 137),
        ("Exited (0) 2 hours ago", 0),
        ("Up 5 hours (healthy)", None),
        ("Restarting (1) 5 seconds ago", None),
    ],
)
def test_a_stopped_container_says_how_it_exited(status: str, code: int | None) -> None:
    """The list's ``Status`` carries the exit code."""
    assert exit_code(status) == code
    listed = _container("a", "webserver") | {"State": "exited", "Status": status}
    assert docker._instance(listed).exit_code == (code if "Exited" in status else None)


def _one_shot(total: int, system: int) -> dict[str, Any]:
    """A sample as ``one-shot`` sends it: no previous reading alongside."""
    return {
        **STATS,
        "cpu_stats": {
            "cpu_usage": {"total_usage": total},
            "system_cpu_usage": system,
            "online_cpus": 2,
        },
        "precpu_stats": {"cpu_usage": {"total_usage": 0}, "system_cpu_usage": 0},
    }


async def test_stats_take_one_sample_and_cpu_from_the_last_read(
    engine: Docker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Docker's default stats call waits a second for a second sample; a
    one-shot read is immediate, so CPU comes from this read against the
    last one. The first read has nothing to compare with yet, and a read
    sooner than ``MIN_CPU_WINDOW`` after the last (the sampler and a viewer
    in step) gets the last share rather than a fraction of a second's."""
    clock = [0.0]
    monkeypatch.setattr(docker.time, "monotonic", lambda: clock[0])
    engine.samples = [
        _one_shot(1_000_000, 10_000_000),
        _one_shot(3_000_000, 20_000_000),
        _one_shot(3_000_100, 20_000_100),
    ]
    runtime = _runtime(engine)
    first = await runtime.stats("a")
    clock[0] = 5.0
    second = await runtime.stats("a")
    clock[0] = 5.5
    soon_after = await runtime.stats("a")
    assert engine.params("/stats") == {"stream": "false", "one-shot": "true"}
    assert first.cpu_percent is None
    assert second.cpu_percent == pytest.approx(40.0)
    assert soon_after.cpu_percent == pytest.approx(40.0)
    assert first.memory_used == 100_000_000


async def test_the_backend_keeps_one_client(
    engine: Docker, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One connection pool to the proxy for every call, not a client (and a
    socket connection) per call; closed when the app shuts down."""
    made: list[int] = []

    class Counted(httpx.AsyncClient):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            made.append(1)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(docker.httpx, "AsyncClient", Counted)
    runtime = _runtime(engine)
    await runtime.services()
    await runtime.stats("a")
    await runtime.logs("a")
    assert len(made) == 1
    await runtime.aclose()


async def test_logs_parse_both_streams(engine: Docker) -> None:
    first, second = await _runtime(engine).logs("a", tail=10)
    assert (first.stream, first.level, first.event) == ("stdout", "error", "boom")
    assert (second.stream, second.text) == ("stderr", "red")


async def test_follow_yields_the_same_lines(engine: Docker) -> None:
    lines = [line async for line in _runtime(engine).follow("a")]
    assert [line.stream for line in lines] == ["stdout", "stderr"]


BOTH = {"stdout": "1", "stderr": "1", "timestamps": "1"}
# 1_790_960_104 seconds after the epoch, with a zone and as the app stores it.
SINCE = datetime(2026, 10, 2, 16, 55, 4)
SINCE_ELSEWHERE = datetime(2026, 10, 2, 9, 55, 4, tzinfo=timezone(-timedelta(hours=7)))


@pytest.mark.parametrize("since", [SINCE, SINCE_ELSEWHERE], ids=["naive", "zoned"])
async def test_logs_are_asked_for_by_how_many_and_since_when(
    since: datetime, engine: Docker
) -> None:
    """The newest ``tail`` lines, or every line from a moment on; following
    starts at the end unless it is given one. A naive moment is UTC."""
    runtime = _runtime(engine)

    await runtime.logs("a", tail=10)
    assert engine.params("/logs") == {**BOTH, "tail": "10"}
    await runtime.logs("a", since=since)
    assert engine.params("/logs") == {**BOTH, "tail": "200", "since": "1790960104"}
    _ = [line async for line in runtime.follow("a")]
    assert engine.params("/logs") == {**BOTH, "tail": "0", "follow": "1"}
    _ = [line async for line in runtime.follow("a", since=since)]
    asked = {**BOTH, "tail": "all", "since": "1790960104", "follow": "1"}
    assert engine.params("/logs") == asked


async def test_tty_logs_are_raw_text() -> None:
    def tty(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"2026-10-02T20:45:39Z one\ntwo")

    assert [line.text for line in await _runtime(tty).logs("a")] == ["one", "two"]


async def test_out_of_memory_is_this_projects_containers_alone(engine: Docker) -> None:
    """Docker's events stream, asked for this project's ``oom`` alone: its
    memory flag is inspect's, which the proxy refuses."""
    found = [event async for event in _runtime(engine).out_of_memory(since=SINCE)]

    assert [(e.id, e.name, e.service) for e in found] == [
        ("a" * 12, f"{PROJECT}-webserver-1", "webserver")
    ]
    assert found[0].at == datetime(2026, 10, 2, 16, 55, 4, 500000, tzinfo=UTC)
    asked = engine.params("/events")
    assert asked["since"] == "1790960104"
    assert json.loads(asked["filters"]) == {
        "type": ["container"],
        "event": ["oom"],
        "label": [f"com.docker.compose.project={PROJECT}"],
    }


async def test_disk_is_scoped_to_the_project(engine: Docker) -> None:
    disk = await _runtime(engine).disk()
    assert disk.containers == {"demo-webserver-1": 10}
    assert disk.volumes == {f"{PROJECT}_storage-data": 2048}


async def test_host_comes_from_the_engine(engine: Docker) -> None:
    host = await _runtime(engine).host()
    assert (host.cpus, host.memory, host.docker_version) == (4, 8_000_000_000, "28.3.0")


@pytest.mark.parametrize(
    "ask",
    [
        lambda runtime: runtime.host(),
        lambda runtime: runtime.restart("demo-redis-1"),
        lambda runtime: anext(runtime.follow("a")),
    ],
    ids=["read", "restart", "follow"],
)
async def test_a_refusal_says_what_was_refused(
    ask: Callable[[DockerRuntime], Awaitable[Any]],
) -> None:
    runtime = _runtime(lambda _: httpx.Response(403, text="forbidden by the proxy"))
    with pytest.raises(RuntimeUnavailableError, match="/(info|restart|logs).* 403"):
        await ask(runtime)


async def test_a_missing_socket_is_unavailable_not_a_crash(tmp_path: Any) -> None:
    backend = DockerRuntime(project=PROJECT, socket_path=str(tmp_path / "absent.sock"))
    with pytest.raises(RuntimeUnavailableError):
        await backend.services()


def test_the_deploy_component_installs_the_docker_backend() -> None:
    runtime.set_runtime(None)
    try:
        assert isinstance(runtime.get_runtime(), DockerRuntime)
    finally:
        runtime.set_runtime(None)


async def test_restart_asks_the_proxy_to_restart_that_container() -> None:
    asked: list[tuple[str, str]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append((request.method, request.url.path))
        return httpx.Response(204)

    await _runtime(handle).restart("demo-redis-1")
    assert asked == [("POST", "/containers/demo-redis-1/restart")]


def test_log_decoder_joins_fragments_per_stream_and_bounds_pending() -> None:
    decoder = LogDecoder()
    assert decoder.feed(_frame(1, "ERROR: split")) == []
    stderr = decoder.feed(_frame(2, "WARNING: other\n"))
    assert stderr[0].stream == "stderr"
    stdout = decoder.feed(_frame(1, " message\n"))
    assert stdout[0].text == "ERROR: split message"
    with pytest.raises(RuntimeUnavailableError, match="limit"):
        LogDecoder().feed(_frame(1, "x" * (1024 * 1024 + 1)))


def test_history_joins_a_line_split_across_frames() -> None:
    """A writer that flushes mid-line spreads one line over two frames: the
    history reads it whole, as following does, and leaves blank lines out."""
    body = _frame(1, "ERROR: split") + _frame(1, " message\n\n") + _frame(2, "tail")
    assert [(line.stream, line.text) for line in history(body)] == [
        ("stdout", "ERROR: split message"),
        ("stderr", "tail"),
    ]


def test_a_proxy_read_cancelled_as_data_arrives_leaves_no_loop_error() -> None:
    """A proxy read cancelled as data arrives logs no ``InvalidStateError``
    (``socket_race``): the runtime guards anyio as it makes its client."""
    uvloop = pytest.importorskip("uvloop")
    errors: list[BaseException | None] = []

    async def race(path: str) -> None:
        runtime = DockerRuntime(socket_path=path)
        runtime._client()
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _, ctx: errors.append(ctx.get("exception")))
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(path)
            listener.listen()
            for _ in range(20):
                stream = await anyio.connect_unix(path)
                peer, _ = listener.accept()
                read = asyncio.create_task(stream.receive())
                await asyncio.sleep(0.001)
                peer.send(b"x")
                read.cancel()
                await asyncio.sleep(0.001)
                await stream.aclose()
                peer.close()
        await runtime.aclose()

    # /tmp: a Unix socket's path is short, and macOS's tmp_path is not.
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        uvloop.run(race(os.path.join(folder, "proxy.sock")))

    assert errors == []
