"""The worker load tests' models: the figures and words they refuse, and a
run's tally as a result."""

from typing import Any

from pydantic import BaseModel, ValidationError
import pytest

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
NONE_SENT = {"tasks_sent": 0, "tasks_completed": 0, "total_duration_seconds": 0.0}
ONE_FAILED = NONE_SENT | {
    "tasks_sent": 1,
    "tasks_failed": 1,
    "failure_rate_percent": 100.0,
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
        (LoadTestMetrics, METRICS, {"tasks_failed": 101}),
        (LoadTestMetrics, METRICS, {"failure_rate_percent": 10.2}),  # it is 10
        (LoadTestMetrics, ONE_FAILED, {"failure_rate_percent": 0.0}),
        (LoadTestMetrics, NONE_SENT, {"failure_rate_percent": 101.0}),
        (LoadTestMetrics, METRICS, {"completion_percentage": 101.0}),
        (LoadTestMetrics, METRICS, {"total_duration_seconds": -0.1}),
        (LoadTestMetrics, METRICS, {"overall_throughput": -0.1}),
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


def test_a_result_that_failed_says_why() -> None:
    with pytest.raises(ValidationError, match="Failed status requires error message"):
        LoadTestResult(**RESULT | {"status": "failed"})


TALLY: dict[str, Any] = {
    "test_id": "test-123",
    "task_type": "io_simulation",
    "tasks_sent": 60,
    "tasks_completed": 58,
    "tasks_failed": 2,
    "total_duration_seconds": 15.5,
    "overall_throughput_per_second": 3.7,
    "failure_rate_percent": 3.3,  # as a tally rounds it
    "completion_percentage": 96.7,
    "batch_size": 5,
    "delay_ms": 100,
    "target_queue": "load_test",
    "start_time": "2023-01-01T10:00:00",
    "end_time": "2023-01-01T10:00:15",
}
NOTHING_DONE = dict.fromkeys(LoadTestMetrics.model_fields, 0)


def test_a_runs_tally_is_its_result() -> None:
    """Some of its tasks failing does not fail the run."""
    result = OrchestratorRawResult(**TALLY).to_load_test_result()

    assert (result.status, result.error) == ("completed", None)
    assert (result.test_id, result.task) == ("test-123", "worker_load_test")
    assert (result.start_time, result.end_time) == (
        TALLY["start_time"],
        TALLY["end_time"],
    )
    assert result.configuration.model_dump() == {
        "task_type": "io_simulation",
        "num_tasks": 60,
        "batch_size": 5,
        "delay_ms": 100,
        "target_queue": "load_test",
    }
    assert result.metrics.model_dump() == NOTHING_DONE | {
        "tasks_sent": 60,
        "tasks_completed": 58,
        "tasks_failed": 2,
        "total_duration_seconds": 15.5,
        "overall_throughput": 3.7,
        "failure_rate_percent": 3.3,
        "completion_percentage": 96.7,
    }


def test_a_tally_with_nothing_finished_is_a_result_too() -> None:
    least = {
        name: TALLY[name]
        for name in ("test_id", "task_type", "tasks_sent", "target_queue")
    }

    result = OrchestratorRawResult(**least).to_load_test_result()

    assert result.metrics.model_dump() == NOTHING_DONE | {"tasks_sent": 60}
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
    assert result.configuration.num_tasks == 1  # the least there can be


def test_what_a_run_was_not_told_is_nothing_and_its_own_queue() -> None:
    assert LoadTestMetrics(**NONE_SENT).model_dump() == NOTHING_DONE
    for asked in (LoadTestConfiguration(), LoadTestConfiguration(target_queue=None)):
        assert (asked.delay_ms, asked.target_queue) == (0, "load_test")
