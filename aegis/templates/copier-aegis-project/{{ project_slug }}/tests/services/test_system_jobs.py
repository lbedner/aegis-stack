"""Tests for the in-process background job runner."""

import asyncio
import os
from pathlib import Path
import subprocess
import threading
from typing import Any
from unittest.mock import AsyncMock

import pytest
from structlog.contextvars import get_contextvars

from app.services.system.jobs import (
    JobHandle,
    JobRunner,
    JobSnapshot,
    JobWork,
    progress_of,
)
from tests._jobs import TIMEOUT_SECONDS


async def _nothing(handle: JobHandle) -> dict[str, Any]:
    return {}


async def _ran(work: JobWork, name: str = "work") -> tuple[JobRunner, JobSnapshot]:
    """``work`` run to its end as a job."""
    runner = JobRunner()
    return runner, await runner.wait(runner.start(name, work))


class TestJobRunner:
    async def test_a_job_runs_to_done_with_its_result(self) -> None:
        async def work(handle: JobHandle) -> dict[str, Any]:
            return {"answer": 42}

        runner, done = await _ran(work)

        assert (done.status, done.result, done.error) == ("done", {"answer": 42}, None)
        # Who asks late still gets how it ended, then the close.
        queue = runner.subscribe(done.job_id)
        assert queue is not None
        assert (await queue.get(), await queue.get()) == (done.as_dict(), None)

    @pytest.mark.parametrize(
        ("raised", "error"),
        [
            (
                ValueError("A QIF import needs an account."),
                "A QIF import needs an account.",
            ),
            (TimeoutError(), "TimeoutError"),  # it says nothing: what it was
        ],
    )
    async def test_a_raising_job_fails_with_the_real_error(
        self, raised: Exception, error: str
    ) -> None:
        async def work(handle: JobHandle) -> dict[str, Any]:
            raise raised

        _, failed = await _ran(work)

        assert (failed.status, failed.error) == ("failed", error)

    async def test_the_latest_job_of_a_name_is_found_without_waiting(self) -> None:
        """No await: a caller checks it and starts one as a single step."""
        runner, _ = await _ran(_nothing, "index:docs")
        second = runner.start("index:docs", _nothing)
        runner.start("index:code", _nothing)

        assert runner.latest("index:docs").job_id == second  # type: ignore[union-attr]
        assert runner.latest("index:gone") is None
        await runner.wait(second)

    async def test_a_job_runs_as_a_run_of_its_own_id(self) -> None:
        """What the work logs lands under the job's id (``run_log``), and
        the snapshot says which run to read."""
        seen: list[str] = []

        async def work(handle: JobHandle) -> dict[str, Any]:
            seen.append(get_contextvars().get("run_id", ""))
            return {}

        _, done = await _ran(work)

        assert seen == [done.job_id] == [done.run_id]
        assert "run_id" not in get_contextvars()

    async def test_subscribers_see_labels_then_the_terminal_event(self) -> None:
        runner = JobRunner()
        release = asyncio.Event()

        async def work(handle: JobHandle) -> dict[str, Any]:
            await release.wait()
            await handle.label_writer()("step two")
            return {"ok": True}

        job_id = runner.start("stepper", work, label="step one")
        queue = runner.subscribe(job_id)
        assert queue is not None
        release.set()

        async with asyncio.timeout(TIMEOUT_SECONDS):
            seen = [snapshot async for snapshot in runner.follow(job_id, queue)]

        assert [(s["status"], s["label"]) for s in seen] == [
            ("running", "step one"),  # as it stood when asked
            ("running", "step two"),
            ("done", "step two"),
        ]
        assert seen[-1]["result"] == {"ok": True}

    async def test_unknown_job_id_has_no_state_and_no_stream(self) -> None:
        runner = JobRunner()

        assert runner.get("nope") is None and runner.subscribe("nope") is None

    async def test_finished_jobs_are_evicted_oldest_first(self) -> None:
        runner = JobRunner(max_finished=2)
        ids = [runner.start(f"j{i}", _nothing) for i in range(3)]
        for job_id in ids:
            await runner.wait(job_id)

        runner.start("j3", _nothing)  # trips eviction

        assert [job_id for job_id in ids if runner.get(job_id)] == ids[1:]


@pytest.fixture
def pg_backup(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The backup module of a Postgres stack, its backups in ``tmp_path``."""
    from app.services.system import backup

    if not hasattr(backup, "subprocess"):
        pytest.skip("only a Postgres stack restores with a client")
    monkeypatch.setattr(backup, "backup_dir", lambda: tmp_path)
    return backup


@pytest.mark.parametrize(
    ("job", "asked", "runs"),
    [
        ("backup_database_job", [], ["pg_dump"]),
        # What is there is dumped first, then the backup is piped into psql.
        ("restore_database_from_backup", ["b.sql"], ["pg_dump", "sh"]),
    ],
)
async def test_a_dump_or_a_restore_runs_off_the_event_loop(
    pg_backup: Any,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    job: str,
    asked: list[str],
    runs: list[str],
) -> None:
    """pg_dump and psql block for their whole duration: on the loop they
    freeze every other scheduled job."""
    seen: list[tuple[str, threading.Thread]] = []

    def ran(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append((cmd[0], threading.current_thread()))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(pg_backup.subprocess, "run", ran)
    (tmp_path / "b.sql").write_text("-- dump")

    assert await getattr(pg_backup, job)(*asked) is not False

    assert [command for command, _ in seen] == runs
    assert all(thread is not threading.main_thread() for _, thread in seen)


class TestPostgresRestore:
    async def test_without_a_safety_backup_nothing_is_restored(
        self, pg_backup: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Going on would replace the data with no way back to it."""
        (tmp_path / "b.dump").write_text("dump")
        ran: list[str] = []
        said: list[str] = []

        def full_disk(
            cmd: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            ran.append(cmd[0])
            if cmd[0] == "pg_dump":
                Path(cmd[cmd.index("-f") + 1]).write_text("half")
            return subprocess.CompletedProcess(cmd, 1, "", "No space left on device")

        monkeypatch.setattr(pg_backup.subprocess, "run", full_disk)
        monkeypatch.setattr(pg_backup.logger, "error", said.append)

        assert not await pg_backup.restore_database_from_backup("b.dump")

        assert ran == ["pg_dump"]
        assert "No space left on device" in said[0]
        assert [f.name for f in tmp_path.iterdir()] == ["b.dump"]

    @pytest.mark.parametrize("name", ["b.dump", "b.sql"])
    @pytest.mark.parametrize("whole", [True, False])
    async def test_a_dump_goes_in_whole_or_not_at_all(
        self,
        pg_backup: Any,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        name: str,
        whole: bool,
    ) -> None:
        """``pg_restore`` here prints its file and fails on one cut short;
        ``psql`` keeps what it was given."""
        for client, does in {
            "pg_restore": 'cat "$3"; grep -q complete "$3"',
            "psql": 'echo "$*" > psql.args; cat > psql.in',
        }.items():
            (tmp_path / client).write_text(f"#!/bin/sh\n{does}\n")
            (tmp_path / client).chmod(0o755)
        monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(pg_backup, "_dump_database", AsyncMock())
        # psql stops on the timeout: a server older than the client has none.
        rows = "COPY note FROM stdin;\n1\n"
        end = "\\.\n-- PostgreSQL database dump complete\n" if whole else ""
        (tmp_path / name).write_text(f"SET transaction_timeout = 0;\n{rows}{end}")

        await pg_backup.restore_database_from_backup(name)

        given = (tmp_path / "psql.in").read_text()
        assert given.endswith(end if whole else "the dump was not read whole;\n")
        assert (rows in given) is (whole or name == "b.dump")
        assert "transaction_timeout" not in given
        args = (tmp_path / "psql.args").read_text()
        assert "ON_ERROR_STOP=1 --single-transaction -c DO $$" in args


def test_how_far_a_job_is_is_read_off_its_label() -> None:
    """The first "N of M" a label says, whatever the words around it."""
    assert progress_of("Indexing 50 of 200 files...") == (50, 200)
    assert progress_of("3 of 12 · reads 1 of 2 pages") == (3, 12)
    assert progress_of("Reading...") is None
