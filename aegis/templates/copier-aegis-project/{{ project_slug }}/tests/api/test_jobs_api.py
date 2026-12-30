"""The jobs API lists every job, not only the one you asked about."""

import asyncio

from fastapi.testclient import TestClient

from app.services.system.jobs import JobHandle, get_job_runner
from tests._audit import as_admin


async def test_every_job_is_listed_the_running_one_first(client: TestClient) -> None:
    runner = get_job_runner()
    finish = asyncio.Event()

    async def held(job: JobHandle) -> dict[str, int]:
        await finish.wait()
        return {}

    async def done(job: JobHandle) -> dict[str, int]:
        return {"pages": 1}

    running = runner.start("jobs-api:held", held)
    ended = [runner.start(f"jobs-api:{n}", done) for n in ("one", "two")]
    for job_id in ended:
        await runner.wait(job_id)

    listed = as_admin(client).get("/api/v1/jobs")
    finish.set()
    await runner.wait(running)

    assert listed.status_code == 200, listed.text
    rows = [row for row in listed.json() if row["name"].startswith("jobs-api:")]
    assert [(r["job_id"], r["status"]) for r in rows] == [
        (running, "running"),
        (ended[1], "done"),
        (ended[0], "done"),
    ]
    assert all(row["started_at"] for row in rows)
