"""What the worker's and the HTTP load tests share: the rules their models
hold results to, the ratings and advice, and the store results are kept in."""

from itertools import count
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, ValidationError
import pytest

from app.services.load_test.common import storage
from app.services.load_test.common.analysis import (
    RatingBands,
    RecommendationThresholds,
    build_recommendations,
    rate_bucket,
)
from app.services.load_test.common.models import (
    BaseLoadTestMetrics,
    BaseLoadTestResult,
    PerformanceAnalysisBase,
    ValidationStatus,
)
from app.services.load_test.common.storage import RedisResultStore
from tests._fake_redis import FakeRedis

METRICS: dict[str, Any] = {
    "tasks_sent": 100,
    "tasks_completed": 100,
    "total_duration_seconds": 1.0,
}
RESULT: dict[str, Any] = {
    "status": "completed",
    "test_id": "tid-1",
    "configuration": {},
    "metrics": METRICS,
}
RATINGS = {"throughput_rating": "good", "efficiency_rating": "excellent"}


def _refused(model: type[BaseModel], fields: dict[str, Any]) -> list[str]:
    """The fields ``model`` refuses, of the ``fields`` it is given."""
    with pytest.raises(ValidationError) as refusal:
        model(**fields)
    return [str(part) for error in refusal.value.errors() for part in error["loc"]]


@pytest.mark.parametrize(
    ("wrong", "field"),
    [
        ({"tasks_sent": 10, "tasks_completed": 11}, "tasks_completed"),
        (
            {"tasks_sent": 10, "tasks_completed": 0, "tasks_failed": 11},
            "tasks_failed",
        ),
        # 5 failed of 100 sent is 5%.
        ({"tasks_failed": 5, "failure_rate_percent": 50.0}, "failure_rate_percent"),
        ({"failure_rate_percent": 100.1}, "failure_rate_percent"),
        ({"tasks_sent": -1}, "tasks_sent"),
        ({"total_duration_seconds": -0.1}, "total_duration_seconds"),
        ({"completion_percentage": 101.0}, "completion_percentage"),
    ],
)
def test_figures_that_cannot_be_are_refused(wrong: dict[str, Any], field: str) -> None:
    assert _refused(BaseLoadTestMetrics, METRICS | wrong) == [field]


def test_a_failure_rate_may_be_rounded() -> None:
    thirds = {"tasks_sent": 3, "tasks_completed": 2, "tasks_failed": 1}

    BaseLoadTestMetrics(**METRICS | thirds, failure_rate_percent=33.3)


def test_a_result_that_failed_says_why() -> None:
    assert BaseLoadTestResult(**RESULT).analysis is None
    BaseLoadTestResult(**RESULT | {"status": "failed", "error": "boom"})
    with pytest.raises(ValidationError, match="requires error"):
        BaseLoadTestResult(**RESULT | {"status": "failed"})


@pytest.mark.parametrize(
    ("model", "fields", "field"),
    [
        (BaseLoadTestResult, RESULT | {"status": "pending"}, "status"),
        (
            PerformanceAnalysisBase,
            RATINGS | {"throughput_rating": "amazing"},
            "throughput_rating",
        ),
        (
            ValidationStatus,
            {"performance_signature_match": "ok"},
            "performance_signature_match",
        ),
    ],
)
def test_a_word_there_is_none_of_is_refused(
    model: type[BaseModel], fields: dict[str, Any], field: str
) -> None:
    assert _refused(model, fields) == [field]


def test_a_run_nobody_analysed_is_unverified() -> None:
    assert ValidationStatus().model_dump() == {
        "test_type_verified": False,
        "expected_metrics_present": False,
        "performance_signature_match": "unknown",
        "issues": [],
    }


HIGHER = RatingBands(excellent=50, good=20, fair=10, higher_is_better=True)
# HTTP p95 latency, in ms.
LOWER = RatingBands(excellent=100, good=500, fair=2000, higher_is_better=False)


@pytest.mark.parametrize(
    ("bands", "value", "rating"),
    [
        (HIGHER, 75.0, "excellent"),
        (HIGHER, 50.0, "excellent"),  # on the line is the better of the two
        (HIGHER, 30.0, "good"),
        (HIGHER, 20.0, "good"),
        (HIGHER, 15.0, "fair"),
        (HIGHER, 10.0, "fair"),
        (HIGHER, 5.0, "poor"),
        (HIGHER, 0.0, "poor"),
        (LOWER, 50.0, "excellent"),
        (LOWER, 100.0, "excellent"),
        (LOWER, 300.0, "good"),
        (LOWER, 500.0, "good"),
        (LOWER, 1500.0, "fair"),
        (LOWER, 2000.0, "fair"),
        (LOWER, 5000.0, "poor"),
    ],
)
def test_a_value_is_rated_by_its_bands(
    bands: RatingBands, value: float, rating: str
) -> None:
    assert rate_bucket(value, bands) == rating


WORKER = RecommendationThresholds(
    low_throughput=10.0, high_failure_rate=5.0, long_duration=60.0, small_task_count=200
)
HTTP = RecommendationThresholds(
    low_throughput=100.0,
    high_failure_rate=1.0,
    long_duration=30.0,
    small_task_count=1000,
)


@pytest.mark.parametrize(
    ("thresholds", "measured", "advice"),
    [
        (WORKER, {}, []),
        (WORKER, {"throughput": 5.0}, ["Low throughput detected"]),
        (WORKER, {"failure_rate": 12.5}, ["High failure rate (12.5%)"]),
        # A long run of many tasks is a long run, not a saturated worker.
        (WORKER, {"duration": 120.0, "tasks_sent": 5000}, []),
        (WORKER, {"duration": 120.0, "tasks_sent": 50}, ["Long execution time"]),
        # Healthy for a worker, anemic for an HTTP server.
        (WORKER, {"throughput": 50.0}, []),
        (HTTP, {"throughput": 50.0}, ["Low throughput detected"]),
    ],
)
def test_advice_is_given_past_each_services_thresholds(
    thresholds: RecommendationThresholds, measured: dict[str, Any], advice: list[str]
) -> None:
    healthy = {
        "throughput": 100.0,
        "failure_rate": 0.0,
        "duration": 1.0,
        "tasks_sent": 1000,
    }

    given = build_recommendations(**healthy | measured, thresholds=thresholds)

    assert len(given) == len(advice)
    for told, start in zip(given, advice, strict=True):
        assert told.startswith(start)


class Redis(FakeRedis):
    """With what else the store asks: ``set``'s expiry and ``ZREM``."""

    closed = False

    async def set(self, key: str, value: str, nx: bool = False, **how: Any) -> Any:
        self.ttl[key] = how["ex"]
        return await super().set(key, value, nx)

    async def zrem(self, key: str, *members: str) -> None:
        for member in members:
            self.zsets[key].pop(member, None)

    async def aclose(self) -> None:
        self.closed = True


class TestRedisResultStore:
    """A string per result and a sorted set of the recent ones' ids."""

    @pytest.fixture
    def redis(self) -> Redis:
        return Redis()

    @pytest.fixture
    async def store(
        self, redis: Redis, monkeypatch: pytest.MonkeyPatch
    ) -> RedisResultStore[BaseLoadTestResult]:
        """One holding ``a``, ``b`` and ``c``, saved in that order."""
        clock = count(1.0)
        monkeypatch.setattr(storage, "time", SimpleNamespace(time=clock.__next__))
        store = RedisResultStore(redis, "test_lt", BaseLoadTestResult, ttl_seconds=60)
        for test_id in "abc":
            await store.save(BaseLoadTestResult(**RESULT | {"test_id": test_id}))
        return store

    async def test_a_result_reads_back_as_saved(
        self, store: RedisResultStore[BaseLoadTestResult]
    ) -> None:
        kept = BaseLoadTestResult(
            **RESULT | {"test_id": "a"}, start_time="2026-05-17T14:00:00"
        )
        await store.save(kept)

        assert await store.get("a") == kept
        assert await store.get("none") is None

    async def test_everything_kept_is_under_the_prefix_and_expires(
        self, store: RedisResultStore[BaseLoadTestResult], redis: Redis
    ) -> None:
        results = {f"test_lt:results:{test_id}" for test_id in "abc"}

        assert redis.strings.keys() == results
        assert redis.zsets.keys() == {"test_lt:recent"}
        assert redis.ttl == dict.fromkeys(results | {"test_lt:recent"}, 60)

    async def test_the_recent_are_listed_newest_first_up_to_the_limit(
        self, store: RedisResultStore[BaseLoadTestResult]
    ) -> None:
        listed = [
            [r.test_id for r in await store.list_recent(limit)] for limit in (10, 2, 0)
        ]

        assert listed == [["c", "b", "a"], ["c", "b"], []]

    async def test_with_none_kept_none_are_listed(self) -> None:
        store = RedisResultStore(Redis(), "test_lt", BaseLoadTestResult)

        assert await store.list_recent(10) == []

    async def test_a_deleted_one_is_gone_from_both(
        self, store: RedisResultStore[BaseLoadTestResult], redis: Redis
    ) -> None:
        await store.delete("b")

        assert "test_lt:results:b" not in redis.strings
        assert redis.zsets["test_lt:recent"].keys() == {"a", "c"}

    async def test_an_expired_one_is_not_listed_and_leaves_the_index(
        self, store: RedisResultStore[BaseLoadTestResult], redis: Redis
    ) -> None:
        """Its string expires on its own; its id in the index does not."""
        del redis.strings["test_lt:results:b"]

        listed = await store.list_recent(10)

        assert [result.test_id for result in listed] == ["c", "a"]
        assert redis.zsets["test_lt:recent"].keys() == {"a", "c"}

    async def test_closing_it_closes_its_client_if_that_can_be_closed(
        self, store: RedisResultStore[BaseLoadTestResult], redis: Redis
    ) -> None:
        """So the CLI shuts down before its event loop does."""
        await store.aclose()
        await RedisResultStore(object(), "test_lt", BaseLoadTestResult).aclose()

        assert redis.closed
