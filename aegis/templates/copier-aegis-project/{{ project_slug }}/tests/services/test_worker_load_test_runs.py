"""A worker load test is sent by its caller and counted from task history.

No job runs it: a job sending the load competes with that load for the
worker, holds a slot in the queue it measures, and outlives its claim on a
long run, so it is redelivered and sends the whole load again.
"""

import asyncio
from collections.abc import Callable
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.cli import load_test, load_test_display, theme
from app.components.worker import pools
from app.components.worker.constants import LoadTestTypes, TaskNames
from app.components.worker.task_history.shared import _TASK_KEY_PREFIX
from app.i18n import t
from app.services.load_test.worker import runs
from app.services.load_test.worker.models import LoadTestConfiguration
from app.services.load_test.worker.service import LoadTestService
from tests._cli import invoke
from tests._fake_redis import FakeRedis


def _config(**overrides: Any) -> LoadTestConfiguration:
    values: dict[str, Any] = {
        "num_tasks": 25,
        "task_type": LoadTestTypes.IO_SIMULATION,
        "batch_size": 10,
        "target_queue": "load_test",
    }
    return LoadTestConfiguration(**(values | overrides))


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []

    async def enqueue(task_name: str, queue: str) -> str:
        calls.append((task_name, queue))
        return f"job-{len(calls)}"

    monkeypatch.setattr(runs, "_enqueue", enqueue)
    return calls


def test_the_caller_sends_every_task_itself(sent: list[tuple[str, str]]) -> None:
    redis = FakeRedis()

    async def go() -> str:
        test_id = await runs.start(redis, _config())
        await runs.send(redis, test_id, _config())
        return test_id

    test_id = asyncio.run(go())

    assert sent == [(TaskNames.IO_SIMULATION_TASK, "load_test")] * 25
    progress = asyncio.run(runs.read(redis, test_id))
    assert progress is not None
    assert progress["tasks_sent"] == 25 and not progress["finished"]
    assert asyncio.run(runs.recent(redis, 5)) == [test_id]


def test_a_run_is_counted_from_its_tasks_records() -> None:
    run = {
        "config": _config(num_tasks=3).model_dump_json(),
        "started_at": "2026-10-08T10:00:00+00:00",
        "sent_at": "2026-10-08T10:00:01+00:00",
    }
    tasks = [
        {"status": "completed", "finished_at": "2026-10-08T10:00:04+00:00"},
        {"status": "failed", "finished_at": "2026-10-08T10:00:03+00:00"},
        {"status": "running"},
    ]

    progress = runs.tally("wlt_1", run, sent=3, tasks=tasks)

    assert progress["tasks_completed"] == 1 and progress["tasks_failed"] == 1
    assert not progress["finished"]

    tasks[2] = {"status": "completed", "finished_at": "2026-10-08T10:00:05+00:00"}
    done = runs.tally("wlt_1", run, sent=3, tasks=tasks)

    assert (done["sending"], done["finished"]) == (False, True)
    assert done["total_duration_seconds"] == 5.0  # start to the last finish
    assert done["overall_throughput_per_second"] == 0.4  # 2 completed / 5s
    assert (done["completion_percentage"], done["failure_rate_percent"]) == (66.7, 33.3)


def test_a_run_still_sending_is_not_finished_when_its_tasks_are() -> None:
    run = {
        "config": _config(num_tasks=50).model_dump_json(),
        "started_at": "2026-10-08T10:00:00+00:00",
    }
    tasks = [{"status": "completed", "finished_at": "2026-10-08T10:00:01+00:00"}]

    progress = runs.tally("wlt_1", run, sent=1, tasks=tasks)

    assert (progress["sending"], progress["finished"]) == (True, False)


def test_an_unknown_run_reads_as_none() -> None:
    assert asyncio.run(runs.read(FakeRedis(), "wlt_missing")) is None


def test_the_result_is_analysed_once_the_run_finishes(
    monkeypatch: pytest.MonkeyPatch, sent: list[tuple[str, str]]
) -> None:
    from app.services.load_test.worker import service

    redis = FakeRedis()

    async def client() -> FakeRedis:
        return redis

    monkeypatch.setattr(service, "events_redis", client)
    config = _config(num_tasks=2, batch_size=2)
    test_id = asyncio.run(service.LoadTestService.enqueue_load_test(config))

    assert asyncio.run(service.LoadTestService.get_load_test_result(test_id)) is None

    for job_id in ("job-1", "job-2"):
        redis.hashes[f"{_TASK_KEY_PREFIX}{job_id}"] = {
            "status": "completed",
            "finished_at": "2099-01-01T00:00:00+00:00",
        }
    result = asyncio.run(service.LoadTestService.get_load_test_result(test_id))

    assert result is not None and result["status"] == "completed"
    assert result["metrics"]["tasks_completed"] == 2
    assert result["analysis"] is not None


def test_a_finished_run_is_read_once_then_kept(sent: list[tuple[str, str]]) -> None:
    """A finished run's tally is stored with it: the page re-reads it every
    two seconds, and its tasks' records need not be read again."""
    redis = FakeRedis()
    config = _config(num_tasks=2, batch_size=2)
    test_id = asyncio.run(runs.start(redis, config))
    asyncio.run(runs.send(redis, test_id, config))
    for job_id in ("job-1", "job-2"):
        redis.hashes[f"{_TASK_KEY_PREFIX}{job_id}"] = {
            "status": "completed",
            "finished_at": "2099-01-01T00:00:00+00:00",
        }
    first = asyncio.run(runs.read(redis, test_id))
    for job_id in ("job-1", "job-2"):
        del redis.hashes[f"{_TASK_KEY_PREFIX}{job_id}"]  # history expired

    assert first is not None and first["finished"]
    assert asyncio.run(runs.read(redis, test_id)) == first


def test_a_run_that_stopped_sending_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    redis = FakeRedis()

    async def refuse(task_name: str, queue: str) -> str:
        raise ConnectionError("redis went away")

    monkeypatch.setattr(runs, "_enqueue", refuse)
    test_id = asyncio.run(runs.start(redis, _config()))
    with pytest.raises(ConnectionError):
        asyncio.run(runs.send(redis, test_id, _config()))

    progress = asyncio.run(runs.read(redis, test_id))
    assert progress is not None and progress["finished"] and not progress["sending"]
    assert "redis went away" in progress["error"]


@pytest.mark.parametrize(
    "config, why",
    [
        (_config(num_tasks=10_001), "10,000"),
        (_config(target_queue="nowhere"), "nowhere"),
    ],
)
def test_a_run_started_in_the_background_is_bounded(
    monkeypatch: pytest.MonkeyPatch, config: LoadTestConfiguration, why: str
) -> None:
    """The API and Overseer start runs that this server sends: capped, and
    only to a queue a worker reads."""
    from app.services.load_test.worker import service

    async def client() -> FakeRedis:
        return FakeRedis()

    monkeypatch.setattr(service, "events_redis", client)
    with pytest.raises(ValueError, match=why):
        asyncio.run(service.LoadTestService.begin_load_test(config))


RESULT: dict[str, Any] = {
    "status": "completed",
    "metrics": {"tasks_sent": 60, "tasks_completed": 58, "failure_rate_percent": 3.3},
    "analysis": {"recommendations": ["High failure rate (3.3%). Check the logs."]},
}
LATER = "load-test results wlt_1"


class TestFromTheShell:
    """``load-test``: a run is waited for, or its id is said to read it by."""

    @pytest.fixture(autouse=True)
    def closed(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """The brokers a command opened, closed on the loop it opened them."""
        closed = AsyncMock()
        monkeypatch.setattr(pools, "shutdown_brokers", closed)
        return closed

    @pytest.fixture
    def started(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """What each run was asked for."""
        started = AsyncMock(return_value="wlt_1")
        monkeypatch.setattr(LoadTestService, "enqueue_load_test", started)
        return started

    @pytest.mark.parametrize(
        ("command", "kind"),
        [
            ("run", LoadTestTypes.CPU_INTENSIVE),
            ("cpu", LoadTestTypes.CPU_INTENSIVE),
            ("io", LoadTestTypes.IO_SIMULATION),
            ("memory", LoadTestTypes.MEMORY_OPERATIONS),
        ],
    )
    @pytest.mark.parametrize(
        ("wait", "result", "shown"),
        [
            ("--wait", RESULT, [True, False]),
            ("--wait", None, [False, True]),  # it gave up waiting
            ("--no-wait", RESULT, [False, True]),
        ],
    )
    def test_a_run_shows_its_result_or_where_it_will_be(
        self,
        started: AsyncMock,
        monkeypatch: pytest.MonkeyPatch,
        command: str,
        kind: LoadTestTypes,
        wait: str,
        result: dict[str, Any] | None,
        shown: list[bool],
    ) -> None:
        poll = AsyncMock(return_value=result)
        monkeypatch.setattr(load_test, "_poll_for_result_with_progress", poll)

        said = invoke(["load-test", command, "-n", "7", wait])

        assert said.exit_code == 0, said.output
        assert [
            text in said.output for text in (t("loadtest.results_title"), LATER)
        ] == shown
        assert poll.await_count == (wait == "--wait")
        [config] = started.await_args.args
        assert (config.num_tasks, config.task_type) == (7, kind)

    @pytest.mark.parametrize("command", ["run", "cpu", "io", "memory"])
    def test_a_run_that_cannot_start_says_why(
        self, started: AsyncMock, closed: AsyncMock, command: str
    ) -> None:
        started.side_effect = ConnectionError("no broker")

        said = invoke(["load-test", command])

        assert said.exit_code == 1 and "no broker" in said.output
        closed.assert_awaited_once()

    def test_a_result_is_read_back_by_its_id(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        read = AsyncMock(side_effect=[RESULT, RESULT, None])
        monkeypatch.setattr(LoadTestService, "get_load_test_result", read)

        shown, as_json, none = [
            invoke(["load-test", "results", "wlt_1", *how])
            for how in ((), ("--json",), ())
        ]

        said = " ".join(shown.output.split())
        assert "3.3%" in said and "58" in said
        assert t("loadtest.rec.high_failure", rate="3.3")[:40] in said
        assert json.loads(as_json.output) == RESULT
        assert (shown.exit_code, as_json.exit_code, none.exit_code) == (0, 0, 1)

    @pytest.mark.parametrize(
        ("asked", "names", "code"),
        [
            ((), list(LoadTestTypes), 0),
            (("io_simulation",), [LoadTestTypes.IO_SIMULATION], 0),
            (("nothing",), [], 1),
        ],
    )
    def test_a_type_is_described_or_they_all_are(
        self, asked: tuple[str, ...], names: list[LoadTestTypes], code: int
    ) -> None:
        said = invoke(["load-test", "info", *asked])

        assert said.exit_code == code
        described = {
            kind: t(f"loadtest.type.{kind.value}.name") for kind in LoadTestTypes
        }
        assert [
            kind for kind, name in described.items() if name in said.output
        ] == names


@pytest.mark.parametrize(
    ("ratings", "colours"),
    [
        (("excellent", "good", "low"), (theme.ACCENT, theme.ACCENT, theme.ACCENT)),
        (("fair", "poor", "medium"), (theme.WARNING, theme.ERROR, theme.WARNING)),
        (("poor", "fair", "high"), (theme.ERROR, theme.WARNING, theme.ERROR)),
    ],
)
def test_a_rating_is_coloured_by_how_bad_it_is(
    ratings: tuple[str, ...], colours: tuple[str, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    screen = MagicMock()
    monkeypatch.setattr(load_test_display, "console", screen)
    names = ("throughput_rating", "efficiency_rating", "queue_pressure")
    analysis = {"performance_analysis": dict(zip(names, ratings, strict=True))}

    load_test_display._display_performance_analysis(analysis)

    [table] = screen.print.call_args.args
    cells = table.columns[1].cells
    assert [cell[1:].split("]")[0] for cell in cells] == list(colours)


@pytest.mark.parametrize(
    ("say", "value", "key"),
    [
        (load_test_display._t_status, "completed", "loadtest.status.completed"),
        (load_test_display._t_rating, "good", "loadtest.rating.good"),
        (load_test_display._t_pressure, "high", "loadtest.pressure.high"),
        (load_test_display._t_validation, True, "loadtest.validation.yes"),
        (load_test_display._t_validation, False, "loadtest.validation.no"),
        (load_test_display._t_validation, "verified", "loadtest.validation.verified"),
    ],
)
def test_a_word_of_the_result_is_said_in_the_readers_language(
    say: Callable[[Any], str], value: Any, key: str
) -> None:
    assert say(value) == t(key) != key
    assert say("of its own") == "of its own"  # no word for it: as it is


def test_advice_is_said_in_the_readers_language() -> None:
    advice = ["Low throughput", "High failure rate (3.3%)", "Long execution time"]

    assert load_test_display._t_recommendations([*advice, "Rest."]) == [
        t("loadtest.rec.low_throughput"),
        t("loadtest.rec.high_failure", rate="3.3"),
        t("loadtest.rec.long_execution"),
        "Rest.",
    ]


@pytest.mark.parametrize(("timeout", "result"), [(60, RESULT), (-1, None)])
async def test_a_result_is_asked_for_until_it_is_there_or_the_time_is_up(
    monkeypatch: pytest.MonkeyPatch, timeout: int, result: dict[str, Any] | None
) -> None:
    """A Redis that does not answer once is asked again."""
    answers = AsyncMock(side_effect=[None, OSError("gone"), RESULT])
    monkeypatch.setattr(LoadTestService, "get_load_test_result", answers)
    monkeypatch.setattr(load_test_display.asyncio, "sleep", AsyncMock())

    found = await load_test_display._poll_for_result_with_progress("wlt_1", timeout)

    assert found == result


@pytest.mark.parametrize(("delay_ms", "waits"), [(500, [0.5, 0.5]), (0, [])])
async def test_a_runs_batches_are_spaced_as_asked(
    sent: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    delay_ms: int,
    waits: list[float],
) -> None:
    """Between them, not after the last."""
    slept = AsyncMock()
    monkeypatch.setattr(runs.asyncio, "sleep", slept)
    config = _config(num_tasks=6, batch_size=2, delay_ms=delay_ms)

    await runs.send(FakeRedis(), "wlt_1", config)

    assert [call.args[0] for call in slept.await_args_list] == waits


async def test_the_latest_runs_come_first() -> None:
    redis = FakeRedis()
    redis.zsets[runs.RECENT_KEY] = {"wlt_1": 1.0, "wlt_2": 2.0, "wlt_3": 3.0}

    assert await runs.recent(redis, 2) == ["wlt_3", "wlt_2"]
