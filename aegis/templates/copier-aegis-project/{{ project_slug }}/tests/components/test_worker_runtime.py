"""What each worker process runs with, checked against the settings.

The web process cannot see a worker's command line, and each engine has
its own defaults, so every worker reports what it was launched with next
to what ``Settings.WORKER_QUEUES`` asks for, and the Overseer compares.
"""

import subprocess
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from app.components.worker import runtime
from app.core.queue_workers import QueueWorker
from tests._fake_redis import FakeRedis


@pytest.mark.parametrize(
    ("engine", "flags", "runs"),
    [
        ("taskiq", ["--workers", "1", "--max-async-tasks=50"], (1, 50)),
        ("dramatiq", ["-p", "2", "--threads", "15"], (2, 15)),
        ("taskiq", [], (2, 100)),  # left out, the engine's own defaults
    ],
)
def test_a_worker_reads_its_command_line(
    engine: str, flags: list[str], runs: tuple[int, int]
) -> None:
    found = runtime.launch_settings(engine, [engine, "worker", "app.q", *flags])
    assert (found["processes"], found["concurrency"]) == runs


@pytest.mark.parametrize(
    ("queue", "asked"),
    [
        ("load_test", (50, "WORKER_QUEUES[load_test]")),
        ("media", (7, "WORKER_QUEUE_DEFAULT")),
    ],
)
def test_a_queues_concurrency_names_the_setting_it_is_from(
    monkeypatch: pytest.MonkeyPatch, queue: str, asked: tuple[int, str]
) -> None:
    listed = {"load_test": QueueWorker(concurrency=50)}
    monkeypatch.setattr(runtime.settings, "WORKER_QUEUES", listed)
    monkeypatch.setattr(
        runtime.settings, "WORKER_QUEUE_DEFAULT", QueueWorker(concurrency=7)
    )
    assert runtime.configured(queue) == asked


class TestDiscoveryCheck:
    def test_names_that_match_no_queue(self) -> None:
        found = runtime.unknown_queues(["system", "sytem"], ["system", "load_test"])
        assert found == ["sytem"]

    def test_a_worker_will_not_start_on_a_misnamed_queue(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            runtime.settings, "WORKER_QUEUES", {"sytem": QueueWorker(concurrency=5)}
        )
        with pytest.raises(SystemExit, match="sytem"):
            runtime.check_queues()

    def test_the_shipped_queues_pass(self) -> None:
        runtime.check_queues()

    def test_the_entrypoint_can_ask_a_queues_concurrency(self) -> None:
        """``scripts/entrypoint.sh`` runs this module first, before anything
        else is imported, so its imports must not loop back into it."""
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "app.components.worker.runtime",
                "concurrency",
                "system",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip().isdigit()


def _report(**overrides: Any) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "worker": "host:42",
        "queue": "load_test",
        "engine": "taskiq",
        "version": "0.12.6",
        "processes": 1,
        "concurrency": 50,
    }
    return runtime.report(**(fields | overrides))


class TestReports:
    def test_a_report_holds_what_runs_and_what_was_asked_for(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            runtime.settings,
            "WORKER_QUEUES",
            {"load_test": QueueWorker(concurrency=50)},
        )
        report = _report(concurrency=100)
        assert report["concurrency"] == 100
        assert report["configured"] == 50
        assert report["source"] == "WORKER_QUEUES[load_test]"

    async def test_a_published_report_reads_back_and_expires(self) -> None:
        redis = FakeRedis()
        await runtime.publish_runtime(redis, _report())
        key = runtime.runtime_key("host:42")
        assert redis.ttl[key] == runtime.RUNTIME_TTL_SECONDS
        (back,) = await runtime.read_runtime(redis)
        assert back["worker"] == "host:42" and back["concurrency"] == "50"


async def test_a_report_that_cannot_be_written_never_breaks_the_worker() -> None:
    """Nor from Dramatiq's hooks, which are synchronous."""
    down = MagicMock()
    down.hset.side_effect = ConnectionError("Redis down")
    await runtime.publish_runtime(down, _report())
    runtime.publish_runtime_sync(down, _report())
    assert down.hset.call_count == 2
