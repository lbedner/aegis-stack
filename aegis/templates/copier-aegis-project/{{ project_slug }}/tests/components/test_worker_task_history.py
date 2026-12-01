"""The worker's task history: one record per job, expiring on its own, and
a per-queue index of them that must not outlive the records."""

from datetime import UTC, datetime, timedelta

import pytest

from app.components.worker.task_history import (
    clear_queue_history,
    get_queue_stats,
    list_tasks_by_queue,
    record_task_enqueued,
    record_task_started,
)
from app.components.worker.task_history.read import RECENT_TASKS
from app.components.worker.task_history.shared import (
    _QUEUE_INDEX_PREFIX,
    _TASK_KEY_PREFIX,
)
from app.core.config import settings
from tests._fake_redis import FakeRedis

INDEX = f"{_QUEUE_INDEX_PREFIX}system"


@pytest.mark.asyncio
async def test_the_index_drops_jobs_whose_record_has_expired() -> None:
    """A record expires after its TTL; its id in the index did not, and a
    busy queue's index grew without end (146k ids for 14k records)."""
    redis = FakeRedis()
    old = (datetime.now(UTC) - timedelta(days=2)).timestamp()
    redis.zsets[INDEX] = {"expired-job": old}

    await record_task_enqueued(redis, "new-job", "work", "system")

    assert list(redis.zsets[INDEX]) == ["new-job"]


@pytest.mark.asyncio
async def test_every_write_keeps_the_configured_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A job that skipped enqueue recording is written at its start: with
    the history set to a week, it keeps a two-day-old entry, and its own
    record lives the week too."""
    monkeypatch.setattr(settings, "TASK_HISTORY_TTL_SECONDS", 7 * 86400)
    redis = FakeRedis()
    old = (datetime.now(UTC) - timedelta(days=2)).timestamp()
    redis.zsets[INDEX] = {"two-days-old": old}

    await record_task_started(redis, "cron-job", "work", "system")

    assert set(redis.zsets[INDEX]) == {"two-days-old", "cron-job"}
    assert redis.ttl[f"{_TASK_KEY_PREFIX}cron-job"] == 7 * 86400


def _completed_tasks(redis: FakeRedis, count: int) -> None:
    now = datetime.now(UTC).timestamp()
    for i in range(count):
        redis.zsets.setdefault(INDEX, {})[f"job-{i}"] = now + i
        redis.hashes[f"{_TASK_KEY_PREFIX}job-{i}"] = {"status": "completed"}


@pytest.mark.asyncio
async def test_queue_stats_read_the_recent_tasks() -> None:
    """The health check counts statuses on every tick: over the recent
    window, never every task the index holds."""
    redis = FakeRedis()
    _completed_tasks(redis, RECENT_TASKS + 5)

    stats = await get_queue_stats(redis, "system")

    assert stats["total"] == stats["completed"] == RECENT_TASKS


@pytest.mark.asyncio
async def test_a_status_filter_reads_the_recent_tasks() -> None:
    """Filtering the task list by status reads the same window, not the
    whole index, on every page view."""
    redis = FakeRedis()
    _completed_tasks(redis, RECENT_TASKS + 5)

    _, total = await list_tasks_by_queue(redis, "system", status="completed")

    assert total == RECENT_TASKS


@pytest.mark.asyncio
async def test_clearing_a_queue_deletes_its_records_in_batches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One delete per batch, not a round trip per record."""
    redis = FakeRedis()
    _completed_tasks(redis, 2500)
    calls: list[int] = []
    delete = redis.delete

    async def counted(*keys: str) -> None:
        calls.append(len(keys))
        await delete(*keys)

    monkeypatch.setattr(redis, "delete", counted)

    assert await clear_queue_history(redis, "system") == 2500
    assert not redis.hashes and INDEX not in redis.zsets
    assert len(calls) <= 4
