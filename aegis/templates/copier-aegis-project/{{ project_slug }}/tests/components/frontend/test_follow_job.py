"""Following a server job's SSE stream, minus the server."""

from contextlib import asynccontextmanager
import json
from typing import Any

import pytest

from app.components.frontend.controls.jobs import JobOutcome, follow_job, follow_jobs


class _Response:
    def __init__(self, status: int, frames: list[Any]) -> None:
        self.status_code = status
        self._frames = frames

    async def aiter_lines(self):
        for frame in self._frames:
            if isinstance(frame, Exception):
                raise frame
            yield "event: status"
            yield f"data: {json.dumps(frame)}"
            yield ""


class _Api:
    def __init__(self, status: int, frames: list[Any]) -> None:
        self._response = _Response(status, frames)

    @asynccontextmanager
    async def stream(self, method: str, endpoint: str, timeout: float | None = None):
        yield self._response


RUNNING = {"status": "running", "label": "page 1 of 2"}


@pytest.mark.parametrize(
    ("status", "frames", "labels", "outcome"),
    [
        (
            200,
            [RUNNING, {"status": "done", "result": {"read": 2}}],
            ["page 1 of 2"],
            JobOutcome(result={"read": 2}),
        ),
        (
            200,
            [{"status": "failed", "error": "model not found"}],
            [],
            JobOutcome(error="model not found"),
        ),
        (404, [], [], JobOutcome(error="Could not follow the job (HTTP 404).")),
        (
            200,
            [RUNNING],
            ["page 1 of 2"],
            JobOutcome(error="The job stream ended without a result."),
        ),
        (
            200,
            [RUNNING, RuntimeError("connection reset")],
            ["page 1 of 2"],
            JobOutcome(error="connection reset"),
        ),
    ],
    ids=["done", "failed", "bad status", "ended early", "dropped"],
)
async def test_a_job_is_followed_to_how_it_ended(
    status: int, frames: list[Any], labels: list[str], outcome: JobOutcome
) -> None:
    """Never a hang and never a raise, whatever the stream does."""
    said: list[str] = []

    assert await follow_job(_Api(status, frames), "j1", on_label=said.append) == outcome
    assert said == labels


async def test_following_every_job_hands_each_snapshot_over() -> None:
    seen: list[dict[str, Any]] = []
    api = _Api(
        200,
        [
            {"job_id": "a", "status": "running", "label": "page 1"},
            {"job_id": "b", "status": "done", "result": {"read": 2}},
        ],
    )

    await follow_jobs(api, on_snapshot=seen.append)

    assert [s["job_id"] for s in seen] == ["a", "b"]


async def test_following_every_job_ends_with_the_tab() -> None:
    seen: list[dict[str, Any]] = []
    api = _Api(200, [{"job_id": "a", "status": "running", "label": "page 1"}])

    await follow_jobs(api, on_snapshot=seen.append, alive=lambda: False)

    assert seen == []
