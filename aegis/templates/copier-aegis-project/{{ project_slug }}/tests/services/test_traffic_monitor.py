"""TrafficMonitor, the "who's hammering you" store: requests counted per
source in hourly buckets, in this process or in Redis, and the middleware
that counts them."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
import httpx
import pytest

from app.components.backend.middleware import traffic
from app.components.backend.middleware.traffic import TrafficMonitor
from app.components.backend.security import network_owner
from app.core.concurrency import settle
from app.core.config import settings
from tests._fake_redis import FakeRedis

HOUR = 3600


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """The monitor's clock, held at ``now``, on the hour."""
    held = SimpleNamespace(now=500_000 * HOUR, time=lambda: held.now)
    monkeypatch.setattr(traffic, "time", held)
    return held


@pytest.fixture(params=["memory", "redis"])
def monitor(request: pytest.FixtureRequest) -> TrafficMonitor:
    found = TrafficMonitor(redis_url=None)
    if request.param == "redis":
        found._redis = FakeRedis()
    return found


async def _seen(monitor: TrafficMonitor, *ips: str | None) -> None:
    for ip in ips:
        await monitor.record(ip)


async def _snapshot(monitor: TrafficMonitor, **asked: Any) -> dict[str, Any]:
    usual = {"window_hours": 1, "limit": 10}
    dominance = {"dominance_share": 0.5, "dominance_floor": 100}
    return await monitor.snapshot(**(usual | dominance | asked))


async def test_ranks_sources_by_volume_with_shares(monitor: TrafficMonitor) -> None:
    await _seen(monitor, *["1.1.1.1"] * 15, *["9.9.9.9"] * 80, *["2.2.2.2"] * 5)

    snap = await _snapshot(monitor, limit=2)

    assert snap["total_requests"] == 100
    assert [(s["ip"], s["requests"], s["share"]) for s in snap["sources"]] == [
        ("9.9.9.9", 80, 0.8),
        ("1.1.1.1", 15, 0.15),
    ]


@pytest.mark.parametrize(
    ("requests", "dominant"),
    [
        ({"8.8.8.8": 100, "1.1.1.1": 100}, "8.8.8.8"),  # on both thresholds
        ({"8.8.8.8": 99}, None),  # all of it, but too few to matter
        ({f"10.0.0.{n}": 110 for n in range(3)}, None),  # many, no one source
    ],
    ids=["dominant", "under the floor", "under the share"],
)
async def test_one_source_is_dominant_past_both_thresholds(
    monitor: TrafficMonitor, requests: dict[str, int], dominant: str | None
) -> None:
    for ip, count in requests.items():
        await _seen(monitor, *[ip] * count)

    lead = (await _snapshot(monitor))["dominant"]

    assert (lead and lead["ip"]) == dominant


async def test_a_window_sums_its_hours_and_no_more(
    monitor: TrafficMonitor, clock: SimpleNamespace
) -> None:
    await _seen(monitor, "1.1.1.1", "9.9.9.9")
    clock.now += HOUR
    await _seen(monitor, "1.1.1.1")
    clock.now += HOUR

    async def total(hours: int) -> tuple[int, int]:
        snap = await _snapshot(monitor, window_hours=hours)
        return snap["total_requests"], sum(s["requests"] for s in snap["sources"])

    assert [await total(hours) for hours in (1, 2, 3)] == [(0, 0), (1, 1), (3, 3)]


async def test_a_day_later_an_hours_count_is_gone(clock: SimpleNamespace) -> None:
    """Dropped from this process as the next is counted; Redis lets its own
    go, an hour past the day so the oldest is whole while it is read."""
    memory, redis = TrafficMonitor(redis_url=None), TrafficMonitor(redis_url=None)
    redis._redis = store = FakeRedis()
    for monitor in (memory, redis):
        await _seen(monitor, "1.1.1.1")

    clock.now += 23 * HOUR
    await _seen(memory, "9.9.9.9")
    assert (await _snapshot(memory, window_hours=48))["total_requests"] == 2
    clock.now += HOUR
    await _seen(memory, "9.9.9.9")
    assert (await _snapshot(memory, window_hours=48))["total_requests"] == 2

    assert set(store.ttl) == {*store.zsets, *store.strings}
    assert set(store.ttl.values()) == {25 * HOUR}


async def test_blank_ip_is_ignored(monitor: TrafficMonitor) -> None:
    await _seen(monitor, None, "")

    assert await _snapshot(monitor, window_hours=6) == {
        "backend": monitor.backend,
        "window_hours": 6,
        "total_requests": 0,
        "sources": [],
        "dominant": None,
    }


async def test_past_the_cap_the_lightest_source_goes_but_still_counts(
    monitor: TrafficMonitor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(traffic, "_MAX_SOURCES_PER_BUCKET", 2)
    await _seen(monitor, "8.8.8.8", "8.8.8.8", "9.9.9.9", "9.9.9.9", "1.1.1.1")

    snap = await _snapshot(monitor)

    assert {s["ip"] for s in snap["sources"]} == {"8.8.8.8", "9.9.9.9"}
    assert snap["total_requests"] == 5


async def test_a_store_that_is_down_costs_the_count_not_the_request() -> None:
    monitor = TrafficMonitor(redis_url=None)
    monitor._redis = SimpleNamespace()  # every call to it raises

    await _seen(monitor, "1.1.1.1")

    assert (await _snapshot(monitor))["total_requests"] == 0


async def test_reset_clears_state() -> None:
    monitor = TrafficMonitor(redis_url=None)
    await _seen(monitor, "1.2.3.4")

    monitor.reset()

    assert (await _snapshot(monitor))["total_requests"] == 0


async def test_each_source_names_its_network(
    monitor: TrafficMonitor, monkeypatch: pytest.MonkeyPatch
) -> None:
    owners = {"34.31.203.120": network_owner.NetworkOwner(396982, "Google LLC", True)}
    monkeypatch.setattr(network_owner, "lookup", owners.get)
    await _seen(monitor, "34.31.203.120", "10.0.0.1")

    snap = await _snapshot(monitor)

    assert {s["ip"]: s["network"] for s in snap["sources"]} == {
        "34.31.203.120": "Google LLC (hosting)",
        "10.0.0.1": "",
    }


@pytest.mark.parametrize(("enabled", "counted"), [(True, 3), (False, 0)])
async def test_every_request_counts_the_failed_ones_too(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, counted: int
) -> None:
    """Scanners' 404s and the requests that raise are the traffic somebody
    being probed wants to see; switched off, nothing is counted."""
    monitor = TrafficMonitor(redis_url=None)
    monkeypatch.setattr(traffic, "traffic_monitor", monitor)
    monkeypatch.setattr(settings, "TRAFFIC_MONITOR_ENABLED", enabled)
    app = FastAPI()
    traffic.register_middleware(app)

    @app.get("/well")
    async def well() -> str:
        return "well"

    @app.get("/broken")
    async def broken() -> None:
        raise RuntimeError("broken")

    transport = httpx.ASGITransport(app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://app") as client:
        answers = [
            (await client.get(path)).status_code
            for path in ("/well", "/nothing-here", "/broken")
        ]
    await settle()

    assert answers == [200, 404, 500]
    assert (await _snapshot(monitor))["total_requests"] == counted


def test_the_suite_never_counts_into_a_real_redis() -> None:
    """The app's monitor is built at import from ``redis_url_effective``,
    which on the host is the running dev stack's Redis: every test request
    would land in its traffic panel."""
    assert traffic.traffic_monitor.backend == "memory"
