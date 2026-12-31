"""Jobs that outlive the process that started them.

With a worker in the stack, a job's state lives in Redis so the webserver
that took the request and the worker that does the work agree on one
record, and the jobs API answers for ids it never ran itself.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from app.core.config import Settings
from app.services.system import job_store
from app.services.system.job_store import RedisJobStore
from app.services.system.jobs import JobRunner, get_job_runner
from tests._fake_redis import FakeRedis
from tests._jobs import TIMEOUT_SECONDS, shared_store


@pytest.fixture
def store() -> RedisJobStore:
    return RedisJobStore(FakeRedis())


@pytest.fixture
def runner(store: RedisJobStore) -> JobRunner:
    """A process that answers for the store's jobs too, looking often."""
    watching = JobRunner()
    watching.attach_remote(store, poll_seconds=0.01)
    return watching


async def _next(queue: asyncio.Queue[Any]) -> Any:
    """The next thing to arrive, given up on rather than waited for."""
    return await asyncio.wait_for(queue.get(), TIMEOUT_SECONDS)


async def _one(handle: Any) -> dict[str, int]:
    return {"read": 1}


Write = Callable[[RedisJobStore], Awaitable[None]]


@pytest.mark.parametrize(
    ("write", "stands"),
    [
        (None, {"status": "running", "label": "Queued..."}),
        (lambda s: s.set_label("j1", "Page 3 of 10"), {"label": "Page 3 of 10"}),
        # The shape work in this process is handed too.
        (lambda s: s.label_writer("j1")("Page 4 of 10"), {"label": "Page 4 of 10"}),
        (
            lambda s: s.finish("j1", {"read": 10}),
            {"status": "done", "result": {"read": 10}, "label": "Queued..."},
        ),
        (lambda s: s.fail("j1", "no model"), {"status": "failed", "error": "no model"}),
        # The log is under the job's own id until the worker's task is known.
        (lambda s: s.set_run("j1", "task-42"), {"run_id": "task-42"}),
    ],
    ids=["created", "label", "label writer", "finished", "failed", "its run"],
)
async def test_a_job_is_kept_as_it_stands(
    store: RedisJobStore, write: Write | None, stands: dict[str, Any]
) -> None:
    await store.create("j1", "documents-extract:5", "Queued...")
    if write is not None:
        await write(store)

    snapshot = await store.get("j1")

    assert snapshot is not None and snapshot.started_at
    kept = snapshot.as_dict()
    assert kept["name"] == "documents-extract:5"
    assert kept["run_id"] == stands.get("run_id", "j1")
    assert {field: kept[field] for field in stands} == stands


async def test_records_expire_rather_than_pile_up(store: RedisJobStore) -> None:
    await store.create("j1", "x", "start")

    assert store._redis.ttl["jobs:j1"] >= 3600  # a long job outlives it not


async def test_a_job_it_never_ran_is_answered_for(
    store: RedisJobStore, runner: JobRunner
) -> None:
    await store.create("r1", "remote", "Queued...")

    assert runner.get("r1") is None  # not local
    found = await runner.lookup("r1")
    assert found is not None and found.label == "Queued..."
    assert await runner.lookup("ghost") is None
    assert await runner.subscribe_any("ghost") is None


async def test_a_remote_jobs_progress_reaches_who_watches_it(
    store: RedisJobStore, runner: JobRunner
) -> None:
    await store.create("r1", "remote", "Queued...")
    queue = await runner.subscribe_any("r1")
    assert queue is not None
    assert (await _next(queue))["label"] == "Queued..."

    await store.set_label("r1", "page 1")
    seen = await _next(queue)
    assert (seen["status"], seen["label"]) == ("running", "page 1")

    await store.finish("r1", {"read": 1})
    seen = await _next(queue)
    assert (seen["status"], seen["result"]) == ("done", {"read": 1})
    assert await _next(queue) is None


async def test_a_remote_job_already_over_is_told_and_closed(
    store: RedisJobStore, runner: JobRunner
) -> None:
    await store.create("r1", "remote", "Queued...")
    await store.finish("r1", {"read": 1})

    queue = await runner.subscribe_any("r1")

    assert queue is not None
    assert (await _next(queue))["status"] == "done"
    assert await _next(queue) is None


async def test_a_store_that_falls_over_ends_the_stream(
    store: RedisJobStore, runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stream that just stops is a client waiting forever."""
    await store.create("r1", "remote", "Queued...")
    queue = await runner.subscribe_any("r1")
    assert queue is not None
    await _next(queue)

    async def gone(job_id: str) -> None:
        raise ConnectionError("redis is gone")

    monkeypatch.setattr(store, "get", gone)

    assert await _next(queue) is None


async def test_unsubscribing_stops_the_polling(
    store: RedisJobStore, runner: JobRunner, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody is reading the queue; nothing should still be filling it."""
    await store.create("r1", "remote", "Queued...")
    polls: list[str] = []
    get = store.get

    async def counted(job_id: str) -> Any:
        polls.append(job_id)
        return await get(job_id)

    monkeypatch.setattr(store, "get", counted)
    queue = await runner.subscribe_any("r1")
    assert queue is not None
    await asyncio.sleep(0.05)
    assert len(polls) > 1  # it was polling

    runner.unsubscribe("r1", queue)
    await asyncio.sleep(0.05)
    before = len(polls)
    await asyncio.sleep(0.05)

    assert len(polls) == before, "the relay kept polling after nobody was left"


async def test_every_job_is_listed_running_first(
    store: RedisJobStore, runner: JobRunner
) -> None:
    await store.create("a", "documents-extract:1", "Queued...")
    await store.create("b", "documents-extract:2", "Queued...")
    finished = runner.start("documents-extract:3", _one)
    await runner.wait(finished)

    listed = [job.job_id for job in await runner.list_all()]

    assert set(listed[:2]) == {"a", "b"} and listed[2:] == [finished]


async def test_watching_every_job_sees_a_local_one_through(
    runner: JobRunner,
) -> None:
    async def work(handle: Any) -> dict[str, int]:
        handle.set_label("page 1 of 1")
        return {"read": 1}

    queue = runner.subscribe_all()
    await runner.wait(runner.start("documents-extract:1", work, label="Queued..."))
    seen = [queue.get_nowait() for _ in range(queue.qsize())]
    runner.unsubscribe_all(queue)

    assert [(s["status"], s["label"]) for s in seen] == [
        ("running", "Queued..."),
        ("running", "page 1 of 1"),
        ("done", "page 1 of 1"),
    ]
    assert seen[-1]["result"] == {"read": 1}


async def test_watching_every_job_sees_a_remote_one_through(
    store: RedisJobStore, runner: JobRunner
) -> None:
    queue = runner.subscribe_all()
    try:
        await store.create("r", "documents-extract:3", "Queued...")
        assert (await _next(queue))["label"] == "Queued..."
        await store.set_label("r", "page 2 of 5")
        seen = await _next(queue)
        assert (seen["status"], seen["label"]) == ("running", "page 2 of 5")
        await store.finish("r", {"read": 5})
        seen = await _next(queue)
        assert (seen["job_id"], seen["status"]) == ("r", "done")
    finally:
        runner.unsubscribe_all(queue)


async def test_a_store_that_is_down_leaves_the_local_jobs() -> None:
    class Down:
        async def list_jobs(self) -> list[Any]:
            raise ConnectionError("redis is away")

        async def get(self, job_id: str) -> None:
            raise ConnectionError("redis is away")

    runner = JobRunner()
    runner.attach_remote(Down())
    job_id = runner.start("documents-extract:1", _one)
    await runner.wait(job_id)

    assert [job.job_id for job in await runner.list_all()] == [job_id]
    assert await runner.lookup("ghost") is None


async def test_the_shared_store_is_where_this_process_reaches_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """On the host the compose hostname in ``REDIS_URL`` resolves to
    nothing: the store is at ``redis_url_effective``, as every other
    Redis client is."""
    asked: list[str] = []
    at = "redis://localhost:6390"
    monkeypatch.setattr(
        Settings, "redis_url_effective", property(lambda _: at), raising=False
    )
    monkeypatch.setattr(
        RedisJobStore,
        "from_url",
        classmethod(lambda cls, url: asked.append(url) or cls(None)),
    )

    RedisJobStore.shared()

    assert asked == [at]


def test_the_suite_never_reaches_a_real_redis() -> None:
    # Every store is built through ``from_url``, which the suite holds in
    # memory; any URL, so a stack without Redis checks the same.
    assert isinstance(RedisJobStore.from_url("redis://redis:6379")._redis, FakeRedis)


@pytest.fixture
def shared(monkeypatch: pytest.MonkeyPatch) -> RedisJobStore:
    return shared_store(monkeypatch)


async def _never(report: Any) -> dict[str, Any]:
    raise AssertionError("queued work does not run here")


async def test_with_a_worker_the_job_is_queued_naming_its_task(
    shared: RedisJobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    handed: list[tuple[Any, ...]] = []

    async def enqueue(task: str, *args: Any) -> str:
        handed.append((task, *args))
        return "task-42"

    monkeypatch.setattr(job_store, "present", lambda module: True)
    monkeypatch.setattr(job_store, "_enqueue", enqueue)

    job_id = await job_store.start_job("x:1", "some_task", (1, "a"), _never)

    assert handed == [("some_task", job_id, 1, "a")]
    snapshot = await shared.get(job_id)
    assert snapshot is not None
    # The worker binds its task id as the run: that is where the log is.
    assert (snapshot.name, snapshot.run_id) == ("x:1", "task-42")


async def test_without_one_the_work_runs_here(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(job_store, "present", lambda module: False)

    async def work(report: Any) -> dict[str, Any]:
        report("halfway")
        return {"done": True}

    job_id = await job_store.start_job("x:1", "some_task", (), work)

    snapshot = await get_job_runner().wait(job_id)
    assert (snapshot.status, snapshot.label) == ("done", "halfway")
    assert snapshot.result == {"done": True}


async def test_a_hand_off_that_fails_is_written_into_the_record(
    shared: RedisJobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nobody is watching this process's logs: the record outlives it."""

    async def no_broker(task: str, *args: Any) -> str:
        raise ConnectionError("no broker")

    monkeypatch.setattr(job_store, "_enqueue", no_broker)

    with pytest.raises(ConnectionError):
        await job_store.queue_job("x:1", "some_task")

    [snapshot] = await shared.list_jobs()
    assert snapshot.status == "failed"
    assert "no broker" in (snapshot.error or "")


async def test_the_worker_narrates_then_finishes_with_every_label_landed(
    shared: RedisJobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Labels are written without waiting; they still have to land."""
    await shared.create("j1", "x:1", "Queued...")
    written: list[str] = []
    set_label = shared.set_label

    async def noting(job_id: str, label: str) -> None:
        written.append(label)
        await set_label(job_id, label)

    monkeypatch.setattr(shared, "set_label", noting)

    async def work(report: Any) -> dict[str, Any]:
        report("1 of 2")
        report("2 of 2")
        return {"read": 2}

    assert await job_store.narrate("j1", work) == {"read": 2}

    snapshot = await shared.get("j1")
    assert snapshot is not None
    assert (snapshot.status, snapshot.result) == ("done", {"read": 2})
    assert written == ["1 of 2", "2 of 2"]


async def test_work_that_fails_fails_the_record(shared: RedisJobStore) -> None:
    await shared.create("j1", "x:1", "Queued...")

    async def work(report: Any) -> dict[str, Any]:
        raise RuntimeError("model down")

    with pytest.raises(RuntimeError):
        await job_store.narrate("j1", work)

    snapshot = await shared.get("j1")
    assert snapshot is not None
    assert (snapshot.status, snapshot.error) == ("failed", "model down")
