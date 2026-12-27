"""What the HTTP load tests' models add to the shared ones
(``test_load_test_common.py``): the target, latencies and status codes."""

from typing import Any

from pydantic import BaseModel, ValidationError
import pytest

from app.services.load_test.api.models import (
    APILoadTestConfiguration,
    APILoadTestMetrics,
    APILoadTestResult,
    ErrorSample,
    RouteInfo,
)

CONFIG: dict[str, Any] = {
    "method": "GET",
    "path": "/health",
    "requests": 100,
    "clients": 10,
}
METRICS: dict[str, Any] = {
    "tasks_sent": 100,
    "tasks_completed": 95,
    "tasks_failed": 5,
    "failure_rate_percent": 5.0,
    "total_duration_seconds": 1.0,
}
SAMPLE = {"request_index": 5, "error_type": "ConnectError", "message": "refused"}


def test_what_is_left_out_of_a_run_has_a_default() -> None:
    config = APILoadTestConfiguration(**CONFIG)

    assert config.model_dump() == CONFIG | {
        "test_id": None,
        "base_url": "http://localhost:8000",
        "payload": None,
        "payload_generator": None,
        "auth_as": None,
        "headers": {},
        "timeout_s": 30.0,
        "delay_ms": 0,
        "in_process": False,
        "path_params": {},
    }


def test_a_method_may_be_typed_in_lower_case() -> None:
    assert APILoadTestConfiguration(**CONFIG | {"method": "post"}).method == "POST"


@pytest.mark.parametrize(
    ("model", "right", "wrong"),
    [
        (APILoadTestConfiguration, CONFIG, {"method": "FETCH"}),
        (APILoadTestConfiguration, CONFIG, {"path": "health"}),
        (APILoadTestConfiguration, CONFIG, {"requests": 0}),
        (APILoadTestConfiguration, CONFIG, {"clients": 0}),
        (APILoadTestConfiguration, CONFIG, {"timeout_s": 0}),
        (APILoadTestConfiguration, CONFIG, {"timeout_s": -1}),
        (APILoadTestConfiguration, CONFIG, {"delay_ms": -1}),
        (APILoadTestMetrics, METRICS, {"latency_ms_p50": -1.0}),
        (APILoadTestMetrics, METRICS, {"latency_ms_p95": -1.0}),
        (APILoadTestMetrics, METRICS, {"latency_ms_p99": -1.0}),
        (APILoadTestMetrics, METRICS, {"latency_ms_max": -1.0}),
        (APILoadTestMetrics, METRICS, {"tasks_completed": 101}),  # of 100 sent
        (ErrorSample, SAMPLE, {"request_index": -1}),
    ],
)
def test_a_value_out_of_range_is_refused(
    model: type[BaseModel], right: dict[str, Any], wrong: dict[str, Any]
) -> None:
    model(**right)

    with pytest.raises(ValidationError) as refusal:
        model(**right | wrong)

    assert [error["loc"] for error in refusal.value.errors()] == [tuple(wrong)]


def test_a_payload_and_what_generates_one_are_not_both_given() -> None:
    with pytest.raises(ValidationError, match="mutually exclusive"):
        APILoadTestConfiguration(**CONFIG, payload={}, payload_generator="app.x:gen")


class TestAPILoadTestResult:
    def _result(self, **fields: Any) -> APILoadTestResult:
        said = {"status": "completed", "test_id": "tid-1"} | fields
        return APILoadTestResult(
            configuration=APILoadTestConfiguration(
                **CONFIG | {"path": "/items/{item_id}", "path_params": {"item_id": "4"}}
            ),
            metrics=APILoadTestMetrics(
                **METRICS,
                latency_ms_p95=88.2,
                status_codes={200: 95, 500: 5},
                errors=[ErrorSample(**SAMPLE)],
            ),
            **said,
        )

    def test_it_reads_back_from_the_json_it_is_kept_as(self) -> None:
        kept = self._result()

        read = APILoadTestResult.model_validate_json(kept.model_dump_json())

        assert read == kept
        assert read.metrics.status_codes == {200: 95, 500: 5}

    def test_one_that_failed_says_why(self) -> None:
        with pytest.raises(ValidationError, match="requires error"):
            self._result(status="failed")


def test_a_route_with_no_tags_or_placeholders_has_none() -> None:
    info = RouteInfo(method="GET", path="/health", requires_auth=False)

    assert (info.tags, info.path_params) == ([], [])


@pytest.mark.parametrize(
    ("codes", "only_redirects"),
    [({307: 100}, True), ({200: 99, 307: 1}, False), ({}, False)],
)
def test_a_run_of_redirects_says_so_wherever_it_is_shown(
    codes: dict[int, int], only_redirects: bool
) -> None:
    """``/health`` answers 307 to ``/health/``: a run of it measured the
    redirect, not the route."""
    metrics = APILoadTestMetrics(**METRICS, status_codes=codes)

    assert metrics.model_dump()["only_redirects"] is only_redirects
