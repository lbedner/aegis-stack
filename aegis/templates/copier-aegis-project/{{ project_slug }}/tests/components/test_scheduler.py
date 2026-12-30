"""The scheduler process: its heartbeat, the persisted jobs no longer in code
that it lets go of, a pass that fails, and how it stops. The jobs it runs are
``test_scheduler_jobs.py``'s."""

import asyncio
from collections.abc import Callable
import json
import os
from pathlib import Path
import pickle
import time
from typing import Any
from unittest.mock import MagicMock

from apscheduler.job import Job
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytest

from app.components.scheduler import heartbeat, main
from app.components.scheduler.resilient import ResilientScheduler
from app.core.config import settings


@pytest.fixture
def beacon(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The heartbeat's file, away from a running scheduler's own."""
    monkeypatch.setattr(heartbeat, "HEARTBEAT_FILE", tmp_path / "beat")
    return tmp_path / "beat"


async def test_the_heartbeat_is_a_job_that_touches_its_beacon(beacon: Path) -> None:
    job = main.create_scheduler().get_job(heartbeat.HEARTBEAT_JOB_ID)
    assert job is not None
    # Missed a few times before the container reads unhealthy, not once.
    assert job.trigger.interval.total_seconds() <= heartbeat.MAX_AGE_SECONDS / 2

    await job.func()

    assert beacon.exists()


@pytest.mark.parametrize(
    ("age", "code"),
    [(None, 1), (0, 0), (heartbeat.MAX_AGE_SECONDS + 1, 1)],
    ids=["never written", "fresh", "stale"],
)
def test_the_healthcheck_exits_by_how_old_the_beacon_is(
    beacon: Path, age: int | None, code: int
) -> None:
    """The container healthcheck runs this module, so the path and the
    staleness window live in one place rather than in a compose string."""
    if age is not None:
        beacon.touch()
        os.utime(beacon, (time.time() - age,) * 2)

    with pytest.raises(SystemExit) as exited:
        heartbeat.main()

    assert exited.value.code == code


class Kept:
    """The jobs the database holds from an earlier run of the scheduler."""

    def __init__(self, folder: Path) -> None:
        from sqlalchemy import create_engine

        self.folder = folder
        self.engine = create_engine("sqlite://")
        self.table = main.StoredJobs(engine=self.engine).jobs_t
        self.table.create(self.engine)

    def add(self, job_id: str, state: Any) -> None:
        row = {"id": job_id, "next_run_time": 1.0, "job_state": pickle.dumps(state)}
        with self.engine.begin() as db:
            db.execute(self.table.insert().values(row))

    def left(self) -> set[str]:
        with self.engine.begin() as db:
            return {row.id for row in db.execute(self.table.select())}

    def exported(self) -> list[dict[str, Any]]:
        (file,) = self.folder.glob("orphan_jobs_*.json")
        return json.loads(file.read_text())


@pytest.fixture
def kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Kept:
    # A memory-backed scheduler ships neither the sweep nor SQLAlchemy.
    pytest.importorskip("app.services.scheduler.orphans")
    from sqlalchemy.orm import sessionmaker
    from sqlmodel import Session

    from app.core import db

    kept = Kept(tmp_path / "backups")
    monkeypatch.setattr(db, "SessionLocal", sessionmaker(kept.engine, class_=Session))
    monkeypatch.setattr(main, "engine", kept.engine)
    monkeypatch.setattr(main, "init_database", lambda: None)
    monkeypatch.setattr(settings, "DATABASE_BACKUP_DIR", str(kept.folder))
    return kept


def _stored(func: str) -> dict[str, Any]:
    return {"func": func, "trigger": "cron[hour=7]", "args": [], "kwargs": {"n": 1}}


@pytest.mark.parametrize(
    "func",
    ["app.components.scheduler.main:scheduled_run", "app.services.gone:donut_run"],
    ids=["its code is there", "its code is gone"],
)
def test_a_job_no_longer_in_code_is_exported_before_it_is_deleted(
    kept: Kept, func: str
) -> None:
    """Starting makes code the truth by deleting persisted jobs not in it. On
    the first start after an update that is every schedule ever added while
    the app ran: the file is what an operator restores them from."""
    kept.add("morning_donut_run", _stored(func))
    kept.add(heartbeat.HEARTBEAT_JOB_ID, _stored(func))  # in code: kept

    main.create_scheduler()

    assert kept.left() == {heartbeat.HEARTBEAT_JOB_ID}
    assert kept.exported() == [
        {"id": "morning_donut_run", "next_run_time": 1.0, **_stored(func)}
    ]


def test_a_job_that_could_not_be_exported_is_left_and_logged_whole(
    kept: Kept, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where its code is gone, APScheduler deletes it as it starts: what the
    log says is then all there is to restore it from."""
    from app.services.scheduler import orphans

    monkeypatch.setattr(orphans, "logger", said := MagicMock())
    stored = _stored("app.services.gone:donut_run")
    kept.add("morning_donut_run", stored)
    kept.folder.write_text("a file where the folder would go")

    main.create_scheduler()

    assert kept.left() == {"morning_donut_run"}
    assert said.error.call_args.kwargs["jobs"] == [
        {"id": "morning_donut_run", "next_run_time": 1.0, **stored}
    ]


class LockedOnce(MemoryJobStore):
    """A job store whose first write-back fails, as SQLite does under a
    concurrent writer ("database is locked")."""

    failed = False

    def update_job(self, job: Job) -> None:
        if not self.failed:
            self.failed = True
            raise RuntimeError("database is locked")
        super().update_job(job)


async def _runs_after_a_locked_write(
    scheduler_cls: Callable[..., AsyncIOScheduler],
) -> int:
    runs: list[int] = []
    scheduler = scheduler_cls(jobstore_retry_interval=0.05)
    scheduler.add_jobstore(LockedOnce(), "default")
    scheduler.add_job(lambda: runs.append(1), "interval", seconds=0.05)
    scheduler.start()
    await asyncio.sleep(0.5)
    scheduler.shutdown(wait=False)
    return len(runs)


async def test_a_locked_write_back_does_not_stop_the_scheduler() -> None:
    """APScheduler 3.x lets a failed ``update_job`` escape ``wakeup()``
    before the timer is re-armed: the process lives on, the scheduler
    never wakes again. The plain class documents that; ours keeps firing."""
    assert await _runs_after_a_locked_write(AsyncIOScheduler) <= 1
    assert await _runs_after_a_locked_write(ResilientScheduler) > 2


async def test_a_scheduler_that_stops_closes_what_it_opened(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its Redis clients closed while its loop still runs: left to Python,
    each was closed after the loop and logged "Event loop is closed" on
    every restart (2026-10-24)."""
    released: list[bool] = []

    async def nothing() -> None:
        return None

    async def release() -> None:
        released.append(True)

    class _Broken:
        running = False

        def start(self) -> None:
            raise RuntimeError("no start")

    monkeypatch.setattr(main, "apply_saved_overrides", nothing)
    monkeypatch.setattr(main, "create_scheduler", _Broken)
    monkeypatch.setattr(main, "release", release)
    with pytest.raises(RuntimeError, match="no start"):
        await main.run_scheduler()
    assert released == [True]
