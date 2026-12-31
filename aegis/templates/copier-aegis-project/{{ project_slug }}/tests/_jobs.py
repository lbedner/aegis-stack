"""The jobs a test starts: the store a worker narrates into, and waiting for
one to land without guessing at iterations.

The runner's task only advances while the test client is inside a request,
so a test drives the job by asking about it. A fixed number of asks is a
bet on how fast the machine is; CI took that bet and lost.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import time
from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.services.system import job_store
from app.services.system.job_store import RedisJobStore
from app.services.system.jobs import get_job_runner
from tests._fake_redis import FakeRedis

TIMEOUT_SECONDS = 20.0
POLL_SECONDS = 0.02


def wait_for_job(
    client: TestClient, job_id: str, *, timeout: float = TIMEOUT_SECONDS
) -> dict[str, Any]:
    """The job's snapshot once it stops running, or its last one at timeout."""
    deadline = time.monotonic() + timeout
    body: dict[str, Any] = {}
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/jobs/{job_id}").json()
        if body.get("status") != "running":
            return body
        time.sleep(POLL_SECONDS)
    return body


def held_job(
    name: str, label: str, result: dict[str, Any]
) -> tuple[str, asyncio.Event]:
    """A job that says ``label``, then holds until the event is set and
    ends with ``result``; its id, and the event."""
    go = asyncio.Event()

    async def work(handle: Any) -> dict[str, Any]:
        handle.set_label(label)
        await go.wait()
        return result

    return get_job_runner().start(name, work, label="Queued..."), go


async def followed(stream: AsyncIterator[str], go: asyncio.Event) -> list[str]:
    """Every frame ``stream`` sent about a held job, let go at the first."""
    frames = []
    async for frame in stream:
        frames.append(frame)
        go.set()
    return frames


def shared_store(monkeypatch: pytest.MonkeyPatch) -> RedisJobStore:
    """The store a job's helpers open, held open so a test can read it after
    they close theirs."""
    store = RedisJobStore(FakeRedis())

    async def kept_open() -> None:
        return None

    monkeypatch.setattr(store, "aclose", kept_open)
    monkeypatch.setattr(RedisJobStore, "shared", classmethod(lambda cls: store))
    return store


def queued_jobs(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """What is handed to the worker as a job (``job-1``), and no further."""
    queued: list[tuple[Any, ...]] = []

    async def queue_job(*args: Any) -> str:
        queued.append(args)
        return "job-1"

    monkeypatch.setattr(job_store, "queue_job", queue_job)
    return queued
