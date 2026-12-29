"""Job status endpoints: one JSON snapshot, one SSE stream.

Long-running operations return ``202 {"job_id": ...}`` from their own
endpoints (e.g. ``POST /finance/import?background=true``); these two
endpoints are how any client follows the work. The SSE stream is the
primary path (the dashboard's LoadingOverlay consumes it); the JSON
snapshot exists for tests, curl, and anything that cannot hold a stream.

Job ids are single-use uuid4 capability tokens minted per operation, so
one's status carries no auth dependency of its own: knowing the id IS
the authorization, the same trust model as an unguessable download link.
Every job at once, ids and all, is an admin's to read.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.concurrency import until_closing
from app.services.shared.deps import get_admin_reader
from app.services.system.jobs import get_job_runner

router = APIRouter(prefix="/jobs", tags=["jobs"])
ADMINS_ONLY = [Depends(get_admin_reader)]


class JobStatusResponse(BaseModel):
    """Snapshot of one background job."""

    job_id: str
    name: str
    status: str  # "running" | "done" | "failed"
    label: str
    result: dict[str, Any] | None = None
    error: str | None = None
    started_at: str = ""
    run_id: str = ""  # the run whose log is the job's (``JobSnapshot``)


class JobStartedResponse(BaseModel):
    """What a ``?background=true`` endpoint returns with its 202."""

    job_id: str


@router.get("", response_model=list[JobStatusResponse], dependencies=ADMINS_ONLY)
async def list_jobs() -> list[JobStatusResponse]:
    """Every job known here or in the shared store, running first."""
    return [
        JobStatusResponse(**snapshot.as_dict())
        for snapshot in await get_job_runner().list_all()
    ]


@router.get("/events", dependencies=ADMINS_ONLY)
async def all_job_events() -> StreamingResponse:
    """SSE stream of every job's status changes, for a live activity view.

    Stays open until the client leaves; each frame is one job snapshot.
    """
    runner = get_job_runner()
    queue = runner.subscribe_all()

    async def stream() -> AsyncIterator[str]:
        try:
            while True:
                snapshot = await queue.get()
                yield f"event: status\ndata: {json.dumps(snapshot)}\n\n"
        finally:
            runner.unsubscribe_all(queue)

    return StreamingResponse(until_closing(stream()), media_type="text/event-stream")


@router.get("/{job_id}", response_model=JobStatusResponse)
async def job_status(job_id: str) -> JobStatusResponse:
    """Point-in-time job state."""
    snapshot = await get_job_runner().lookup(job_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown job."
        )
    return JobStatusResponse(**snapshot.as_dict())


@router.get("/{job_id}/events")
async def job_events(job_id: str) -> StreamingResponse:
    """SSE stream of job status: label updates, then one terminal event.

    Emits ``event: status`` frames whose data is the job snapshot. The
    stream closes itself after the ``done``/``failed`` frame - a client
    just reads until the terminal status (or the stream ends).
    """
    runner = get_job_runner()
    queue = await runner.subscribe_any(job_id)
    if queue is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Unknown job."
        )

    async def stream() -> AsyncIterator[str]:
        async for snapshot in runner.follow(job_id, queue):
            yield f"event: status\ndata: {json.dumps(snapshot)}\n\n"

    return StreamingResponse(until_closing(stream()), media_type="text/event-stream")
