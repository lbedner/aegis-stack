"""Where a mail import runs: on the worker where the stack has one
(``start_job``), else as a task here. The bytes travel through storage;
the queue carries the key."""

from __future__ import annotations

import importlib.util

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.storage import FilesystemStorage, content_key
from app.services.documents.models import Document
from app.services.mail import jobs
from tests._jobs import queued_jobs, shared_store
from tests._mbox import mbox_bytes, message
from tests._session import opens, rows_of

pytestmark = pytest.mark.usefixtures("no_mail_hooks", "dispatched")

WORKER = importlib.util.find_spec("app.components.worker") is not None


needs_worker = pytest.mark.skipif(not WORKER, reason="no worker in this stack")


@pytest.fixture(autouse=True)
def _session(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(jobs, "get_async_session", opens(async_db_session))


async def test_the_job_reads_the_file_from_storage(files: FilesystemStorage) -> None:
    key = await files.put(mbox_bytes([message(body="one"), message(body="two")]))
    said: list[str] = []

    done = await jobs.run_mail_import(
        key, file_name="export.mbox", owner_user_id=None, report=said.append
    )

    assert (done["messages_new"], done["letters_filed"]) == (2, 2)
    assert said


@needs_worker
async def test_it_is_queued_as_its_task(monkeypatch: pytest.MonkeyPatch) -> None:
    queued = queued_jobs(monkeypatch)

    job_id = await jobs.start_mail_import(
        "sha256/abc", file_name="export.mbox", owner_user_id=7
    )

    assert job_id == "job-1"
    task = ("mail_import_task", "sha256/abc", "export.mbox", 7)
    assert queued == [("mail-import:export.mbox", *task)]


@needs_worker
async def test_the_worker_files_it_for_its_owner_and_finishes_the_job(
    files: FilesystemStorage,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = shared_store(monkeypatch)
    await store.create("job", "mail-import:x.mbox", "Queued...")
    key = await files.put(mbox_bytes([message(body="one")]))

    result = await jobs.run_mail_import_job("job", key, "x.mbox", 7)

    kept = await store.get("job")
    assert kept is not None and (kept.status, kept.result) == ("done", result)
    assert kept.label != "Queued..."
    [letter] = await rows_of(async_db_session, Document)
    assert letter.owner_user_id == 7


@needs_worker
async def test_a_file_that_is_gone_fails_the_job_saying_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = shared_store(monkeypatch)
    await store.create("job", "mail-import:x.mbox", "Queued...")

    with pytest.raises(ValueError, match="no longer there"):
        await jobs.run_mail_import_job("job", content_key(b"gone"), "x.mbox", None)

    kept = await store.get("job")
    assert kept is not None and kept.status == "failed"
    assert "no longer there" in (kept.error or "")
