"""TaskIQ retry policy and lifecycle from the shipping template.

Behavioural cases use real TaskIQ objects and the shared broker constructor,
with in-memory delivery and Redis I/O stubbed. Run with generated-project
TaskIQ dependencies available; the CLI environment alone skips those cases.
"""

from __future__ import annotations

import ast
import asyncio
import socket
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from tests.core._data_after import stub_module
from tests.core._templates import APP

WORKER_DIR = APP / "components/worker"


def _source(name: str) -> str:
    return (WORKER_DIR / name).read_text(encoding="utf-8")


def _tree(name: str) -> ast.Module:
    return ast.parse(_source(name))


@pytest.mark.parametrize(
    ("queue", "task"),
    [
        # A call delivered twice finds its meeting taken.
        ("meetings", "run_meeting_task"),
        # Each try is paid model calls, and a failure is an answer.
        ("system", "run_evals_task"),
        ("system", "generate_evals_task"),
    ],
)
def test_a_task_that_must_run_once_is_not_retried(queue: str, task: str) -> None:
    [registered] = [
        labels
        for node in ast.walk(_tree(f"queues/{queue}_taskiq.py"))
        for name, labels in _registrations(node)
        if name == task
    ]
    assert registered["retry_on_error"] == "False"
    assert "timeout" in registered


def _registrations(node: ast.AST) -> Iterator[tuple[str, dict[str | None, str]]]:
    """``@broker.task(...)`` over a function, or ``name = broker.task(...)(f)``."""
    calls: list[tuple[str, ast.expr]] = []
    if isinstance(node, ast.AsyncFunctionDef):
        calls = [(node.name, each) for each in node.decorator_list]
    elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
        calls = [(ast.unparse(node.targets[0]), node.value.func)]
    for name, call in calls:
        if isinstance(call, ast.Call):
            yield name, {kw.arg: ast.unparse(kw.value) for kw in call.keywords}


@pytest.fixture
def tq() -> Any:
    """The taskiq pieces the behavioural tests need, or skip."""
    return pytest.importorskip("taskiq")


class _Recorder:
    """What post_execute published, recorded, released and idled."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.finished: list[dict[str, Any]] = []
        self.released: list[tuple[str, int]] = []
        self.unbound: list[bool] = []
        self.idle: list[bool] = []


def _load_hooks(tq: Any, recorder: _Recorder, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Exec the template's real ``pre_execute`` and ``post_execute`` with stubbed I/O.

    Same loader shape as ``test_db_template_async_url``: pull the function
    out of the template AST and exec it. Only the Redis-facing names are
    stubbed; the message and result are real taskiq objects.
    """
    tree = _tree("middleware_taskiq.py")
    named = {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }

    async def publish_event(
        redis: Any, event_type: str, queue: str, payload: dict[str, Any] | None = None
    ) -> None:
        recorder.events.append((event_type, payload or {}))

    async def mark_idle(redis: Any) -> None:
        recorder.idle.append(True)

    async def record_task_finished(
        redis: Any,
        task_id: str,
        *,
        success: bool,
        error: str | None = None,
        task_name: str | None = None,
        queue_name: str | None = None,
    ) -> None:
        recorder.finished.append(
            {"task_id": task_id, "success": success, "error": error}
        )

    async def no_io(*args: Any, **kwargs: Any) -> None:
        pass

    stub_module(
        "app.components.worker.task_history",
        monkeypatch,
        record_task_started=no_io,
        record_task_finished=record_task_finished,
    )

    ns: dict[str, Any] = {
        "Any": Any,
        "TaskiqMessage": tq.TaskiqMessage,
        "TaskiqResult": tq.TaskiqResult,
        "NoResultError": tq.NoResultError,
        "publish_event": publish_event,
        "mark_idle": mark_idle,
        "run_log": SimpleNamespace(
            bind=lambda task_id: None, unbind=lambda: recorder.unbound.append(True)
        ),
        "mark_busy": no_io,
        "edges": SimpleNamespace(into=lambda *args, **kwargs: None, QUEUE="queue"),
        "unwrap": lambda task: task,
    }
    used = ("_short_name", "pre_execute", "post_execute")
    exec(
        compile(
            ast.Module([named[each] for each in used], []),
            "middleware.py",
            "exec",
        ),
        ns,
    )  # noqa: S102
    return SimpleNamespace(pre=ns["pre_execute"], post=ns["post_execute"])


def _self_stub(recorder: _Recorder) -> Any:
    return SimpleNamespace(
        _redis=object(),
        _queue_name="system",
        broker=SimpleNamespace(
            release_claim=lambda task_id, attempt=0: recorder.released.append(
                (task_id, attempt)
            )
        ),
    )


def _message(tq: Any) -> Any:
    return tq.TaskiqMessage(
        task_id="job-1",
        task_name="app.components.worker.queues.system:boom",
        labels={},
        args=[],
        kwargs={},
    )


async def test_pending_retry_records_no_terminal_failure(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder()
    hooks = _load_hooks(tq, recorder, monkeypatch)
    result = tq.TaskiqResult(
        is_err=True,
        return_value=None,
        execution_time=0.0,
        error=tq.NoResultError(),
    )
    await hooks.post(_self_stub(recorder), _message(tq), result)
    assert recorder.events == [], "a pending retry must not publish job.failed"
    assert recorder.finished == [], "a pending retry must not write failure history"
    # The attempt really did finish: claim, run log and idle stay correct.
    assert recorder.released == [("job-1", 0)]
    assert recorder.unbound == [True]
    assert recorder.idle == [True]


def _events_middleware(tq: Any, post_execute: Any) -> Any:
    """EventPublishMiddleware's real post_execute on a bare middleware."""

    class _Events(tq.TaskiqMiddleware):
        pass

    _Events.post_execute = post_execute
    middleware = _Events()
    middleware._redis = object()
    middleware._queue_name = "system"
    return middleware


def _shared_broker() -> Any:
    """Run the real broker constructor without starting its Redis connection."""
    redis_broker = pytest.importorskip("taskiq_redis")

    tree = _tree("broker_taskiq.py")
    nodes = [
        node
        for node in tree.body
        if (
            isinstance(node, ast.ImportFrom)
            and node.module in {"__future__", "taskiq"}
            or isinstance(node, ast.ClassDef)
        )
    ]
    ns: dict[str, Any] = {
        "RedisStreamBroker": redis_broker.RedisStreamBroker,
        "socket": socket,
        "asyncio": asyncio,
        "settings": SimpleNamespace(WORKER_MAX_TRIES=3),
        "settings_for": lambda queue: SimpleNamespace(timeout_seconds=30),
    }
    exec(
        compile(ast.Module(body=nodes, type_ignores=[]), "broker_taskiq.py", "exec"), ns
    )
    return ns["PausableRedisStreamBroker"](
        url="redis://localhost:6379", queue_name="taskiq:system"
    )


@pytest.mark.parametrize(
    ("labels", "fails", "runs", "events", "finished"),
    [
        # Three tries in all, and one record of it, with what went wrong.
        ({}, 9, 3, ["job.failed"], (False, "boom")),
        ({"retry_on_error": False}, 9, 1, ["job.failed"], (False, "boom")),
        # A failure that a later try got past is no failure.
        ({}, 1, 2, ["job.completed"], (True, None)),
    ],
)
async def test_a_job_is_recorded_once_it_is_over(
    tq: Any,
    monkeypatch: pytest.MonkeyPatch,
    labels: dict[str, Any],
    fails: int,
    runs: int,
    events: list[str],
    finished: tuple[bool, str | None],
) -> None:
    recorder = _Recorder()
    hooks = _load_hooks(tq, recorder, monkeypatch)
    broker = tq.InMemoryBroker(await_inplace=True)
    broker.queue_name = "taskiq:system"
    broker.add_middlewares(
        *_shared_broker().middlewares, _events_middleware(tq, hooks.post)
    )
    tries: list[int] = []

    @broker.task(**labels)
    async def job() -> str:
        tries.append(1)
        if len(tries) <= fails:
            raise ValueError("boom")
        return "done"

    try:
        sent = await job.kiq()
        await broker.wait_all()
        result = await broker.result_backend.get_result(sent.task_id)
    finally:
        await broker.shutdown()

    assert len(tries) == runs
    assert result.return_value == ("done" if finished[0] else None)
    assert [event for event, _ in recorder.events] == events
    [record] = recorder.finished
    assert (record["success"], record["error"]) == finished
    assert recorder.idle == [True] * runs


async def test_old_attempt_does_not_release_retry_claim(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = _shared_broker()
    broker._keep = AsyncMock()
    recorder = _Recorder()
    hooks = _load_hooks(tq, recorder, monkeypatch)
    middleware = SimpleNamespace(broker=broker, _redis=None)
    messages = []
    for attempt, stream_id in [(0, b"1-0"), (1, b"2-0")]:
        message = tq.TaskiqMessage(
            task_id="job-1",
            task_name="task",
            labels={"_retries": attempt},
            args=[],
            kwargs={},
        )
        data = broker.formatter.dumps(message).message
        broker._delivered("taskiq:system", stream_id, data)
        await hooks.pre(middleware, message)
        messages.append(message)
    # TaskIQ mutates the failed message's retry label while enqueueing the retry.
    messages[0].labels["_retries"] = 1
    try:
        result = tq.TaskiqResult(
            is_err=True, return_value=None, execution_time=0, error=tq.NoResultError()
        )
        await hooks.post(middleware, messages[0], result)
        assert ("job-1", 0) not in broker._claims
        assert ("job-1", 1) in broker._claims
        assert not broker._keeping[("job-1", 1)].cancelling()
    finally:
        for task in broker._keeping.values():
            task.cancel()
        await asyncio.gather(*broker._keeping.values(), return_exceptions=True)
