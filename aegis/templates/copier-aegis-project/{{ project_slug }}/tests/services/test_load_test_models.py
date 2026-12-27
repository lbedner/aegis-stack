"""The worker load tests' models: the figures and words they refuse, and a
run's tally as a result."""

from typing import Any

from pydantic import BaseModel, ValidationError
import pytest

from app.components.worker.constants import LoadTestTypes
from app.services.load_test_models import (
    LoadTestConfiguration,
    LoadTestMetrics,
    LoadTestResult,
    OrchestratorRawResult,
    PerformanceAnalysis,
    ValidationStatus,
)

CONFIG: dict[str, Any] = {"num_tasks": 100, "batch_size": 10, "delay_ms": 50}
METRICS: dict[str, Any] = {
    "tasks_sent": 100,
    "tasks_completed": 90,
    "tasks_failed": 10,
    "failure_rate_percent": 10.0,
    "total_duration_seconds": 30.0,
}
RATINGS = {
    "throughput_rating": "excellent",
    "efficiency_rating": "good",
    "queue_pressure": "low",
}
RESULT: dict[str, Any] = {
    "status": "completed",
    "test_id": "test-123",
    "configuration": CONFIG,
    "metrics": METRICS,
}


@pytest.mark.parametrize(
    ("model", "right", "wrong"),
    [
        (LoadTestConfiguration, CONFIG, {"num_tasks": 0}),
        (LoadTestConfiguration, CONFIG, {"batch_size": 0}),
        (LoadTestConfiguration, CONFIG, {"batch_size": 101}),
        (LoadTestConfiguration, CONFIG, {"delay_ms": -1}),
        (LoadTestConfiguration, CONFIG, {"delay_ms": 5001}),
        (LoadTestMetrics, METRICS, {"tasks_completed": 101}),  # of 100 sent
        (LoadTestMetrics, METRICS, {"tasks_completed": -5}),
        (LoadTestMetrics, METRICS, {"failure_rate_percent": 50.0}),  # it is 10
        (LoadTestMetrics, METRICS, {"failure_rate_percent": 150.0}),
        (LoadTestMetrics, METRICS, {"tasks_sent": -10}),
        (PerformanceAnalysis, RATINGS, {"throughput_rating": "amazing"}),
        (PerformanceAnalysis, RATINGS, {"efficiency_rating": "terrible"}),
        (PerformanceAnalysis, RATINGS, {"queue_pressure": "good"}),
        (ValidationStatus, {}, {"performance_signature_match": "definitely"}),
        (LoadTestResult, RESULT, {"status": "running"}),
    ],
)
def test_a_figure_or_a_word_that_cannot_be_is_refused(
    model: type[BaseModel], right: dict[str, Any], wrong: dict[str, Any]
) -> None:
    model(**right)

    with pytest.raises(ValidationError) as refusal:
        model(**right | wrong)

    assert [error["loc"] for error in refusal.value.errors()] == [tuple(wrong)]


@pytest.mark.parametrize(
    "allowed", [{"num_tasks": 1}, {"num_tasks": 50_000}, {"batch_size": 100}]
)
def test_a_run_may_be_a_smoke_test_or_a_long_one(allowed: dict[str, int]) -> None:
    """There was a floor of 10 tasks and a ceiling of 10,000: five are a
    fair smoke test, and more than that a saturation run."""
    LoadTestConfiguration(**CONFIG | allowed)


@pytest.mark.parametrize("rating", ["unknown", "poor", "fair", "good", "excellent"])
@pytest.mark.parametrize("pressure", ["unknown", "low", "medium", "high"])
def test_every_rating_there_is_may_be_given(rating: str, pressure: str) -> None:
    PerformanceAnalysis(
        throughput_rating=rating, efficiency_rating=rating, queue_pressure=pressure
    )


def test_a_run_nobody_analysed_is_unverified() -> None:
    assert ValidationStatus().model_dump() == {
        "test_type_verified": False,
        "expected_metrics_present": False,
        "performance_signature_match": "unknown",
        "issues": [],
    }


def test_a_result_that_failed_says_why() -> None:
    with pytest.raises(ValidationError, match="Failed status requires error message"):
        LoadTestResult(**RESULT | {"status": "failed"})


TALLY: dict[str, Any] = {
    "test_id": "test-123",
    "task_type": "io_simulation",
    "tasks_sent": 50,
    "tasks_completed": 48,
    "tasks_failed": 2,
    "total_duration_seconds": 15.5,
    "overall_throughput_per_second": 3.1,
    "failure_rate_percent": 4.0,
    "completion_percentage": 96.0,
    "batch_size": 5,
    "delay_ms": 100,
    "target_queue": "load_test",
    "start_time": "2023-01-01T10:00:00",
    "end_time": "2023-01-01T10:00:15",
}


def test_a_runs_tally_is_its_result() -> None:
    """Some of its tasks failing does not fail the run."""
    result = OrchestratorRawResult(**TALLY).to_load_test_result()

    assert (result.status, result.error) == ("completed", None)
    assert (result.test_id, result.task) == ("test-123", "worker_load_test")
    assert (result.start_time, result.end_time) == (
        TALLY["start_time"],
        TALLY["end_time"],
    )
    assert result.configuration == LoadTestConfiguration(
        task_type=LoadTestTypes.IO_SIMULATION,
        num_tasks=50,
        batch_size=5,
        delay_ms=100,
        target_queue="load_test",
    )
    assert result.metrics == LoadTestMetrics(
        tasks_sent=50,
        tasks_completed=48,
        tasks_failed=2,
        total_duration_seconds=15.5,
        overall_throughput=3.1,
        failure_rate_percent=4.0,
        completion_percentage=96.0,
    )


def test_a_tally_with_nothing_finished_is_a_result_too() -> None:
    least = {
        name: TALLY[name]
        for name in ("test_id", "task_type", "tasks_sent", "target_queue")
    }

    result = OrchestratorRawResult(**least).to_load_test_result()

    assert (result.metrics.tasks_completed, result.metrics.tasks_failed) == (0, 0)
    assert (result.start_time, result.end_time) == (None, None)


def test_a_run_that_stopped_sending_failed_and_sent_none() -> None:
    stopped = TALLY | {
        "tasks_sent": 0,
        "tasks_completed": 0,
        "tasks_failed": 0,
        "failure_rate_percent": 0.0,
        "error": "Redis down",
    }

    result = OrchestratorRawResult(**stopped).to_load_test_result()

    assert (result.status, result.error) == ("failed", "Redis down")
