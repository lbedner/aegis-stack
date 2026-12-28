"""``APILoadTestService``: requests sent at a chosen load through the real
httpx, to small apps in this process so no port is bound."""

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
import pytest

from app.services.load_test.api.models import (
    APILoadTestConfiguration,
    APILoadTestMetrics,
    APILoadTestResult,
)
from app.services.load_test.api.service import APILoadTestService
from app.services.load_test.common.storage import RedisResultStore
from tests._fake_redis import FakeRedis


class Echo(BaseModel):
    value: int


class Target:
    """An app to aim at, and what reached it."""

    def __init__(self) -> None:
        self.app = FastAPI()
        self.seen: list[Any] = []
        self.in_flight = 0
        self.most_in_flight = 0
        self.app.get("/health")(self.health)
        self.app.get("/slow")(self.slow)
        self.app.get("/error")(self.error)
        self.app.get("/flaky")(self.flaky)
        self.app.get("/header")(self.header)
        self.app.post("/echo")(self.echo)
        self.app.get("/items/{item_id}/owner/{user_id}")(self.item)
        self.app.get("/files/{name:path}")(self.file)

    async def health(self) -> None:
        self.seen.append("health")

    async def slow(self) -> None:
        self.in_flight += 1
        self.most_in_flight = max(self.most_in_flight, self.in_flight)
        await asyncio.sleep(0.01)
        self.in_flight -= 1

    async def error(self) -> None:
        raise HTTPException(status_code=500, detail="boom")

    async def flaky(self) -> None:
        """Every fourth request fails."""
        self.seen.append("flaky")
        if len(self.seen) % 4 == 0:
            raise HTTPException(status_code=500)

    async def header(self, x_custom: str | None = Header(default=None)) -> None:
        self.seen.append(x_custom)

    async def echo(self, body: Echo) -> None:
        self.seen.append(body.value)

    async def item(self, item_id: str, user_id: str) -> None:
        self.seen.append((item_id, user_id))

    async def file(self, name: str) -> None:
        self.seen.append(name)


@pytest.fixture
def target() -> Target:
    return Target()


def _config(path: str, **fields: Any) -> APILoadTestConfiguration:
    asked = {"method": "GET", "requests": 5, "clients": 2, "in_process": True}
    return APILoadTestConfiguration(path=path, **asked | fields)


async def _run(
    target: Target,
    path: str,
    store: RedisResultStore[APILoadTestResult] | None = None,
    progress: Callable[[int, int], None] | None = None,
    **fields: Any,
) -> APILoadTestResult:
    return await APILoadTestService(store=store).run(
        _config(path, **fields), app=target.app, progress_callback=progress
    )


@pytest.mark.parametrize(
    ("path", "completed", "failed", "codes"),
    [
        ("/health", 20, 0, {200: 20}),
        ("/error", 0, 20, {500: 20}),
        ("/flaky", 15, 5, {200: 15, 500: 5}),
    ],
)
async def test_each_answer_is_counted(
    target: Target, path: str, completed: int, failed: int, codes: dict[int, int]
) -> None:
    result = await _run(target, path, requests=20, clients=5)

    counted = result.metrics
    assert result.status == "completed"
    assert (counted.tasks_sent, counted.tasks_completed, counted.tasks_failed) == (
        20,
        completed,
        failed,
    )
    assert counted.status_codes == codes
    assert counted.failure_rate_percent == failed * 5.0
    assert counted.completion_percentage == completed * 5.0
    assert counted.overall_throughput > 0


async def test_the_slower_the_percentile_the_longer_the_wait(target: Target) -> None:
    metrics: APILoadTestMetrics = (
        await _run(target, "/slow", requests=30, clients=5)
    ).metrics

    waits = [
        metrics.latency_ms_p50,
        metrics.latency_ms_p95,
        metrics.latency_ms_p99,
        metrics.latency_ms_max,
    ]
    assert waits[0] >= 10  # what the route sleeps
    assert waits == sorted(waits)


async def test_no_more_are_in_flight_than_there_are_clients(target: Target) -> None:
    await _run(target, "/slow", requests=20, clients=4)

    assert target.most_in_flight == 4


@pytest.mark.parametrize(
    ("path", "fields", "arrives"),
    [
        ("/echo", {"method": "POST", "payload": {"value": 42}}, 42),
        # Text goes as it is, so its type is the caller's to give.
        (
            "/echo",
            {
                "method": "POST",
                "payload": '{"value": 42}',
                "headers": {"content-type": "application/json"},
            },
            42,
        ),
        ("/header", {"headers": {"x-custom": "hello"}}, "hello"),
        (
            "/items/{item_id}/owner/{user_id}",
            {"path_params": {"item_id": "42", "user_id": "u-9"}},
            ("42", "u-9"),
        ),
        (
            "/items/{item_id}/owner/{user_id}",
            {"path_params": {"item_id": "a?b#c", "user_id": "{item_id}%"}},
            ("a?b#c", "{item_id}%"),
        ),
        ("/files/{name:path}", {"path_params": {"name": "a/b?c"}}, "a/b?c"),
    ],
)
async def test_what_a_request_is_given_reaches_the_route(
    target: Target, path: str, fields: dict[str, Any], arrives: Any
) -> None:
    result = await _run(target, path, **fields)

    assert result.metrics.status_codes == {200: 5}
    assert target.seen == [arrives] * 5


async def test_a_run_missing_part_of_its_path_sends_nothing(target: Target) -> None:
    """A literal ``{name}`` sent on would be a confusing 404 or 422."""
    path = "/items/{item_id}/owner/{user_id}"

    with pytest.raises(ValueError, match=r"unsubstituted params: item_id, user_id\."):
        await _run(target, path)
    with pytest.raises(ValueError, match=r"unsubstituted params: user_id\."):
        await _run(target, path, path_params={"item_id": "only-one"})

    assert target.seen == []


async def test_a_run_in_process_needs_the_app() -> None:
    """It does not fall back to a server somewhere."""
    with pytest.raises(ValueError, match="app"):
        await APILoadTestService().run(_config("/health"), app=None)


async def test_a_run_is_named_and_timed(target: Target) -> None:
    named = await _run(target, "/health", test_id="given-id")
    unnamed = [await _run(target, "/health") for _ in range(2)]

    assert named.test_id == "given-id"
    assert named.start_time and named.end_time
    assert named.start_time <= named.end_time
    assert unnamed[0].test_id.startswith("htl_")
    assert unnamed[0].test_id != unnamed[1].test_id


@pytest.mark.parametrize("path", ["/health", "/error"])
async def test_progress_is_told_once_a_request_failed_or_not(
    target: Target, path: str
) -> None:
    told: list[tuple[int, int]] = []

    await _run(
        target, path, requests=15, clients=5, progress=lambda *at: told.append(at)
    )

    # Requests that end together may be told of in either order.
    assert len(told) == 15
    assert {total for _, total in told} == {15}
    assert max(done for done, _ in told) == 15


async def test_a_storm_of_failures_keeps_a_hundred_samples(target: Target) -> None:
    metrics = (await _run(target, "/error", requests=200, clients=10)).metrics

    assert metrics.tasks_failed == 200
    assert len(metrics.errors) == 100
    assert {(e.error_type, e.message) for e in metrics.errors} == {
        ("HTTP500", "status 500")
    }


async def test_a_run_is_kept_when_there_is_somewhere_to_keep_it(
    target: Target,
) -> None:
    store = RedisResultStore(FakeRedis(), "api_load_test", APILoadTestResult)
    kept = [
        await _run(target, "/health", store=store, test_id=name)
        for name in ("r1", "r2", "r3")
    ]
    service = APILoadTestService(store=store)

    assert await service.get_result("r2") == kept[1]
    assert await service.list_recent(limit=10) == kept[::-1]


async def test_with_nowhere_to_keep_runs_there_are_none() -> None:
    service = APILoadTestService()

    assert await service.get_result("anything") is None
    assert await service.list_recent(limit=10) == []
