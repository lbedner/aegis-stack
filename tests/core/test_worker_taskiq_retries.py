"""TaskIQ retry policy and lifecycle from the shipping template.

Behavioural cases use real TaskIQ objects and the shared broker constructor,
with in-memory delivery and Redis I/O stubbed. Run with generated-project
TaskIQ dependencies available; the CLI environment alone skips those cases.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

WORKER_DIR = (
    Path(__file__).parent.parent.parent
    / "aegis/templates/copier-aegis-project/{{ project_slug }}"
    / "app/components/worker"
)


def _source(name: str) -> str:
    return (WORKER_DIR / name).read_text(encoding="utf-8")


def _tree(name: str) -> ast.Module:
    return ast.parse(_source(name))


def _kwargs(call: ast.Call) -> dict[str | None, ast.expr]:
    return {kw.arg: kw.value for kw in call.keywords}


def _is_false(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and value.value is False


# --- Static: the wiring lives in the shared broker, opt-outs on the tasks ---


def test_meetings_task_opts_out_of_retry() -> None:
    tree = _tree("queues/meetings_taskiq.py")
    task = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "run_meeting_task"
    )
    decorators = [d for d in task.decorator_list if isinstance(d, ast.Call)]
    assert decorators, "run_meeting_task is not registered with broker.task(...)"
    kwargs = _kwargs(decorators[0])
    assert _is_false(kwargs.get("retry_on_error")), (
        "a call delivered twice finds its meeting taken: run_meeting_task "
        "must set retry_on_error=False"
    )
    assert "timeout" in kwargs, "the existing timeout label must survive"


@pytest.mark.parametrize("target", ["run_evals_task", "generate_evals_task"])
def test_evals_registrations_opt_out_of_retry(target: str) -> None:
    tree = _tree("queues/system_taskiq.py")
    registrations = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == target for t in n.targets)
        and isinstance(n.value, ast.Call)
        and isinstance(n.value.func, ast.Call)
    ]
    assert registrations, f"{target} is not registered via broker.task(...)(...)"
    kwargs = _kwargs(registrations[0].value.func)
    assert _is_false(kwargs.get("retry_on_error")), (
        f"each try of {target} is paid model calls, and a failure is an "
        "answer: it must set retry_on_error=False"
    )
    assert "timeout" in kwargs, "the existing timeout label must survive"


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


def _load_post_execute(
    tq: Any, recorder: _Recorder, monkeypatch: pytest.MonkeyPatch
) -> Any:
    """Exec the template's real ``post_execute`` with stubbed I/O.

    Same loader shape as ``test_db_template_async_url``: pull the function
    out of the template AST and exec it. Only the Redis-facing names are
    stubbed; the message and result are real taskiq objects.
    """
    tree = _tree("middleware_taskiq.py")
    short_name = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "_short_name"
    )
    cls = next(
        n
        for n in tree.body
        if isinstance(n, ast.ClassDef) and n.name == "EventPublishMiddleware"
    )
    pre = next(
        n
        for n in cls.body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "pre_execute"
    )
    post = next(
        n
        for n in cls.body
        if isinstance(n, ast.AsyncFunctionDef) and n.name == "post_execute"
    )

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

    history = ModuleType("app.components.worker.task_history")
    history.record_task_started = no_io  # type: ignore[attr-defined]
    history.record_task_finished = record_task_finished  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.components.worker.task_history", history)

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
    exec(
        compile(
            ast.Module(body=[short_name, pre, post], type_ignores=[]),
            "middleware.py",
            "exec",
        ),
        ns,
    )  # noqa: S102
    ns["post_execute"].pre_execute = ns["pre_execute"]
    return ns["post_execute"]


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
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    result = tq.TaskiqResult(
        is_err=True,
        return_value=None,
        execution_time=0.0,
        error=tq.NoResultError(),
    )
    await post_execute(_self_stub(recorder), _message(tq), result)
    assert recorder.events == [], "a pending retry must not publish job.failed"
    assert recorder.finished == [], "a pending retry must not write failure history"
    # The attempt really did finish: claim, run log and idle stay correct.
    assert recorder.released == [("job-1", 0)]
    assert recorder.unbound == [True]
    assert recorder.idle == [True]


async def test_terminal_failure_still_records(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Retries exhausted or opted out: the original error survives."""
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    result = tq.TaskiqResult(
        is_err=True,
        return_value=None,
        execution_time=0.0,
        error=ValueError("boom"),
    )
    await post_execute(_self_stub(recorder), _message(tq), result)
    assert [event for event, _ in recorder.events] == ["job.failed"]
    assert recorder.finished == [
        {"task_id": "job-1", "success": False, "error": "boom"}
    ]
    assert recorder.idle == [True]


async def test_success_still_records_completion(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    result = tq.TaskiqResult(
        is_err=False, return_value="ok", execution_time=0.0, error=None
    )
    await post_execute(_self_stub(recorder), _message(tq), result)
    assert [event for event, _ in recorder.events] == ["job.completed"]
    assert recorder.finished == [{"task_id": "job-1", "success": True, "error": None}]


def _events_middleware(tq: Any, post_execute: Any) -> Any:
    """EventPublishMiddleware's real post_execute on a bare middleware."""

    class _Events(tq.TaskiqMiddleware):
        pass

    _Events.post_execute = post_execute
    middleware = _Events()
    middleware._redis = object()
    middleware._queue_name = "system"
    return middleware


async def test_failing_task_reruns_until_max_tries(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The shared wiring on an InMemoryBroker: 3 tries, one failure record."""
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    broker = tq.InMemoryBroker(await_inplace=True)
    broker.queue_name = "taskiq:system"
    broker.add_middlewares(
        *_shared_broker().middlewares,
        _events_middleware(tq, post_execute),
    )
    runs: list[int] = []

    @broker.task
    async def always_fails() -> None:
        runs.append(1)
        raise ValueError("boom")

    await broker.startup()
    await always_fails.kiq()
    await broker.wait_all()
    assert len(runs) == 3, "WORKER_MAX_TRIES=3 means 3 total attempts"
    assert [event for event, _ in recorder.events] == ["job.failed"], (
        "only the final attempt is a terminal failure"
    )
    assert len(recorder.finished) == 1
    assert recorder.finished[0]["success"] is False


async def test_opted_out_task_runs_once(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    broker = tq.InMemoryBroker(await_inplace=True)
    broker.queue_name = "taskiq:system"
    broker.add_middlewares(
        *_shared_broker().middlewares,
        _events_middleware(tq, post_execute),
    )
    runs: list[int] = []

    @broker.task(retry_on_error=False)
    async def never_retried() -> None:
        runs.append(1)
        raise ValueError("boom")

    await broker.startup()
    await never_retried.kiq()
    await broker.wait_all()
    assert len(runs) == 1
    assert [event for event, _ in recorder.events] == ["job.failed"]
    assert len(recorder.finished) == 1
    assert recorder.finished[0]["success"] is False


def _shared_broker() -> Any:
    """Run the real broker constructor without starting its Redis connection."""
    import asyncio
    import socket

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


async def test_transient_failure_keeps_only_success(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
    broker = tq.InMemoryBroker(await_inplace=True)
    broker.queue_name = "taskiq:system"
    broker.add_middlewares(
        *_shared_broker().middlewares, _events_middleware(tq, post_execute)
    )
    attempts: list[int] = []

    @broker.task
    async def transient() -> str:
        attempts.append(1)
        if len(attempts) == 1:
            raise ValueError("transient")
        return "done"

    try:
        task = await transient.kiq()
        result = await broker.result_backend.get_result(task.task_id)
        assert len(attempts) == 2
        assert not result.is_err
        assert result.return_value == "done"
        assert [event for event, _ in recorder.events] == ["job.completed"]
        assert len(recorder.finished) == 1
        assert recorder.finished[0]["success"] is True
    finally:
        await broker.shutdown()


async def test_old_attempt_does_not_release_retry_claim(
    tq: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from unittest.mock import AsyncMock

    broker = _shared_broker()
    broker._keep = AsyncMock()
    recorder = _Recorder()
    post_execute = _load_post_execute(tq, recorder, monkeypatch)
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
        await post_execute.pre_execute(middleware, message)
        messages.append(message)
    # TaskIQ mutates the failed message's retry label while enqueueing the retry.
    messages[0].labels["_retries"] = 1
    try:
        result = tq.TaskiqResult(
            is_err=True, return_value=None, execution_time=0, error=tq.NoResultError()
        )
        await post_execute(middleware, messages[0], result)
        assert ("job-1", 0) not in broker._claims
        assert ("job-1", 1) in broker._claims
        assert not broker._keeping[("job-1", 1)].cancelling()
    finally:
        for task in broker._keeping.values():
            task.cancel()
        await asyncio.gather(*broker._keeping.values(), return_exceptions=True)
