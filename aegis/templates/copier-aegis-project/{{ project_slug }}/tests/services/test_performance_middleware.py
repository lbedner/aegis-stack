"""The request-performance middleware: each request through the app lands in
``metrics_service``, by route."""

from collections.abc import Iterator
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.backend.middleware.performance import (
    EndpointMetrics,
    RequestMetricsService,
    metrics_service,
)


@pytest.fixture(autouse=True)
def _reset_metrics_service() -> Iterator[None]:
    """The service is the process's: each test starts it empty."""
    metrics_service.reset()
    yield
    metrics_service.reset()


def _counts() -> dict[str, int]:
    return {
        route: seen["count"]
        for route, seen in metrics_service.get_all_metrics().items()
    }


def test_requests_are_counted_by_route(client: TestClient) -> None:
    for _ in range(3):
        assert client.get("/health/").status_code == 200

    assert _counts() == {"GET /health/": 3}
    summary = metrics_service.get_summary_stats()
    assert (summary["total_requests"], summary["tracked_endpoints"]) == (3, 1)


def test_a_response_says_how_long_it_took(client: TestClient) -> None:
    started = time.perf_counter()
    header = client.get("/health/").headers["x-response-time"]
    waited_ms = (time.perf_counter() - started) * 1000

    assert header.endswith("ms")
    assert 0.0 <= float(header.removesuffix("ms")) <= waited_ms


def test_no_percentile_is_past_the_slowest_request() -> None:
    """``statistics.quantiles`` by its default method goes past the largest
    of a few samples."""
    seen = EndpointMetrics()
    service = RequestMetricsService()
    for duration in (10.0, 20.0):
        seen.record(duration)
        service.record("GET", "/health/", duration)

    assert seen.p95_ms == pytest.approx(19.5)
    assert seen.p99_ms == pytest.approx(19.9)
    assert service.get_summary_stats()["p95_ms"] == 19.5


def test_one_request_is_every_percentile_of_itself() -> None:
    seen = EndpointMetrics()
    seen.record(42.0)

    assert (seen.p95_ms, seen.p99_ms) == (42.0, 42.0)


def test_only_the_last_hundred_requests_are_kept() -> None:
    """Percentiles are of those; the counts and extremes are of every one."""
    seen = EndpointMetrics()
    for n in range(150):
        seen.record(float(n))

    assert list(seen.recent_ms) == [float(n) for n in range(50, 150)]
    assert (seen.count, seen.min_ms, seen.max_ms) == (150, 0.0, 149.0)
    assert seen.avg_ms == 74.5


def test_the_slowest_endpoint_is_the_slowest_on_average() -> None:
    service = RequestMetricsService()
    assert service.get_summary_stats()["slowest_endpoint"] is None
    for route, took in (("/fast", 10.0), ("/fast", 600.0), ("/slow", 500.0)):
        service.record("GET", route, took)

    slowest = service.get_summary_stats()["slowest_endpoint"]
    assert (slowest["endpoint"], slowest["avg_ms"]) == ("GET /slow", 500.0)


def test_reading_the_figures_does_not_add_to_them(client: TestClient) -> None:
    """Opening the Performance tab would raise its own numbers. The answer
    may be a 401: that is timed like any other."""
    client.get("/api/v1/metrics/summary")
    client.get("/api/v1/metrics/endpoints")

    assert _counts() == {}


def test_paths_that_are_no_route_share_one_count(client: TestClient) -> None:
    """A scanner walking a wordlist would otherwise fill the memory."""
    for n in range(3):
        client.get(f"/this-route-does-not-exist-{n}")

    assert _counts() == {"GET __unmatched__": 3}


def test_a_request_that_raised_is_counted(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failures are when somebody looks at the Performance tab."""

    def _boom() -> None:
        raise RuntimeError("simulated failure")

    # The app is shared: the route is gone after the test.
    monkeypatch.setattr(app.router, "routes", list(app.router.routes))
    app.add_api_route("/__perf_test_boom", _boom, methods=["GET"])

    with pytest.raises(RuntimeError, match="simulated failure"):
        TestClient(app).get("/__perf_test_boom")

    assert _counts() == {"GET /__perf_test_boom": 1}
