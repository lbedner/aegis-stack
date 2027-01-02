"""The worker's task history: one record per job, expiring on its own, and
a per-queue index of them that must not outlive the records."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.backend.api import task_history as history_api
from app.components.frontend.dashboard.modals.task_history_section import (
    TaskHistorySection,
)
from app.components.worker.task_history import (
    clear_queue_history,
    get_queue_stats,
    get_task_record,
    list_tasks_by_queue,
    record_task_enqueued,
    record_task_started,
)
from app.components.worker.task_history.read import RECENT_TASKS
from app.components.worker.task_history.shared import (
    _QUEUE_INDEX_PREFIX,
    _TASK_KEY_PREFIX,
    _enrich_mapping,
    resolve_arq_task_name,
)
from app.core.config import settings
from app.services.shared.deps import get_admin_reader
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


@pytest.mark.parametrize(
    ("asked", "listed", "total"),
    [
        ({}, [4, 3, 2, 1, 0], 5),
        ({"offset": 1, "limit": 2}, [3, 2], 5),
        ({"offset": 1, "limit": 2, "order": "asc"}, [1, 2], 5),
        ({"status": "failed"}, [3, 1], 2),
        ({"status": "failed", "limit": 1, "order": "asc"}, [1], 2),
        ({"status": "failed", "offset": 1, "limit": 1}, [1], 2),
    ],
)
async def test_a_queues_tasks_are_listed_a_page_at_a_time(
    asked: dict[str, Any], listed: list[int], total: int
) -> None:
    redis = FakeRedis()
    _completed_tasks(redis, 5)
    for i in (1, 3):
        redis.hashes[f"{_TASK_KEY_PREFIX}job-{i}"]["status"] = "failed"
    for i in range(5):
        redis.hashes[f"{_TASK_KEY_PREFIX}job-{i}"]["name"] = str(i)
    redis.zsets[INDEX]["expired"] = 0.0  # its record is gone: so is its entry

    tasks, found = await list_tasks_by_queue(redis, "system", **asked)

    assert ([int(task["name"]) for task in tasks], found) == (listed, total)


async def test_one_task_is_read_by_its_id() -> None:
    redis = FakeRedis()
    _completed_tasks(redis, 1)

    assert await get_task_record(redis, "job-0") == {"status": "completed"}
    assert await get_task_record(redis, "none") is None


async def test_a_history_that_cannot_be_read_is_an_empty_one() -> None:
    redis = FakeRedis()
    redis.strings[INDEX] = "not an index"  # an error reply to all that is asked

    assert await clear_queue_history(redis, "system") == 0
    assert await list_tasks_by_queue(redis, "system") == ([], 0)
    assert set((await get_queue_stats(redis, "system")).values()) == {0}


async def test_an_arq_job_is_named_by_its_record_or_its_result() -> None:
    """Its record goes once it has run."""
    jobs = pytest.importorskip("arq.jobs")
    waiting = jobs.serialize_job("sync_mail", (), {}, 1, 0)
    ran = jobs.serialize_result("clean", (), {}, 1, 0, True, None, 0, 0, "", "q")
    redis = FakeRedis()
    redis.strings = {"arq:job:a": waiting, "arq:result:b": ran}

    assert [await resolve_arq_task_name(redis, job) for job in "abc"] == [
        "sync_mail",
        "clean",
        None,
    ]


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("sync", {"name": "sync", "description": "Reads the mail."}),
        ("gone", {"name": "gone"}),  # a task this build no longer has
        (None, {}),
    ],
)
def test_a_record_says_its_task_and_what_it_does(
    monkeypatch: pytest.MonkeyPatch, name: str | None, kept: dict[str, str]
) -> None:
    sync = SimpleNamespace(__doc__="\n    Reads the mail.\n\n    Every hour.")
    monkeypatch.setattr(
        "app.components.worker.tasks.get_task_by_name", {"sync": sync}.get
    )
    mapping: dict[str, str] = {}

    _enrich_mapping(mapping, name)

    assert mapping == kept


def _task_history_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The history route on its own app, admin check passed, Redis faked."""

    async def fake_redis() -> FakeRedis:
        return FakeRedis()

    monkeypatch.setattr(history_api, "_get_redis", fake_redis)
    app = FastAPI()
    app.include_router(history_api.router, prefix="/api/v1")
    app.dependency_overrides[get_admin_reader] = lambda: None
    return TestClient(app)


@pytest.mark.parametrize(
    "query",
    ["limit=0", "limit=-3", "limit=201", "offset=-1", "order=sideways"],
)
def test_task_history_refuses_bad_pagination(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    """A negative limit reached Redis as a range from the back and answered
    the wrong rows with a 200; bad paging is refused, not quietly changed."""
    client = _task_history_client(monkeypatch)
    assert client.get(f"/api/v1/tasks/history/system?{query}").status_code == 422


@pytest.mark.parametrize("query", ["", "?limit=1", "?limit=200", "?offset=0&order=asc"])
def test_task_history_accepts_pagination_within_limits(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    """The default, both ends of the limit range, and ascending order still
    answer, so the new bounds refuse only what is out of range."""
    client = _task_history_client(monkeypatch)
    response = client.get(f"/api/v1/tasks/history/system{query}")
    assert response.status_code == 200
    assert response.json()["total"] == 0


@pytest.mark.parametrize("page_size", [10, 150])
async def test_all_queues_pages_show_every_task_once(
    monkeypatch: pytest.MonkeyPatch, page_size: int
) -> None:
    """Page two of "All" started each queue further down, so the rows page
    one had dropped were never shown. The API takes at most 200 a request."""
    queues = {
        name: [
            {"job_id": f"{name}-{i}", "enqueued_at": f"{i:04d}-{name}"}
            for i in reversed(range(size))
        ]
        for name, size in (("load_test", 450), ("system", 20))
    }

    async def get(url: str, params: dict[str, Any]) -> dict[str, Any]:
        assert params["limit"] <= 200
        tasks = queues[url.rsplit("/", 1)[-1]]
        page = tasks[params["offset"] : params["offset"] + params["limit"]]
        return {"tasks": page, "total": len(tasks)}

    monkeypatch.setattr("app.core.config.get_available_queues", lambda: list(queues))
    section = SimpleNamespace(
        filters={
            "status": SimpleNamespace(value="all"),
            "queue": SimpleNamespace(value="all"),
        },
        api_client=lambda: SimpleNamespace(get=get),
    )

    seen: list[str] = []
    for offset in range(0, 470, page_size):
        rows, total = await TaskHistorySection.fetch(section, offset, page_size)
        assert total == 470
        assert len(rows) == min(page_size, 470 - offset)
        seen += [row["job_id"] for row in rows]

    every = [task for tasks in queues.values() for task in tasks]
    every.sort(key=lambda task: task["enqueued_at"], reverse=True)
    assert seen == [task["job_id"] for task in every]
