"""Reading a file of mail into documents.

The messages are already parsed by then; this is what the pipeline does
with them. Every session is short - the parse and the extraction
dispatch both happen holding nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import OpenSession
from app.services.documents.domains.extraction import dispatch
from app.services.documents.models import Document, DocumentPage
from app.services.documents.service import DocumentService
from app.services.mail import ingest
from app.services.mail.models import MailAttachment, MailBatch, MailMessage
from app.services.mail.parse import NotMailError
from tests._mbox import PDF, eml_bytes, mbox_bytes, message
from tests._services import Reruns
from tests._session import rows_of

pytestmark = pytest.mark.usefixtures("no_mail_hooks", "dispatched")


class Mail:
    """The ingest on the test's session, and the rows it left."""

    def __init__(self, db: AsyncSession, open_session: OpenSession) -> None:
        self.db, self.open_session = db, open_session

    async def read(
        self, data: bytes, name: str = "x.mbox", **said: Any
    ) -> ingest.MailImportResult:
        return await ingest.ingest_mail(
            self.open_session, data=data, file_name=name, **said
        )

    async def rows(self, model: Any) -> list[Any]:
        return await rows_of(self.db, model)

    async def papers(self) -> list[Document]:
        return [d for d in await self.rows(Document) if d.kind != "letter"]


@pytest.fixture
def mail(async_db_session: AsyncSession, open_session: OpenSession) -> Mail:
    return Mail(async_db_session, open_session)


class TestTheSameFileAgain(Reruns):
    writes = (MailBatch, MailMessage, MailAttachment, Document, DocumentPage)

    @pytest.fixture(autouse=True)
    def _mail(self, mail: Mail) -> None:
        self.mail = mail
        self.data = mbox_bytes(
            [message(attachments=[("s.pdf", "application/pdf", PDF)])]
        )

    async def run(self, db: AsyncSession) -> None:
        await self.mail.read(self.data)

    async def test_it_is_answered_with_the_batch_that_read_it(self) -> None:
        first = await self.mail.read(self.data, "a.mbox")
        again = await self.mail.read(self.data, "b.mbox")

        assert again.batch_id == first.batch_id
        assert again.messages_new == 0


class TestEveryMessageLandsOnce:
    async def test_messages_become_rows_and_letters(self, mail: Mail) -> None:
        result = await mail.read(
            mbox_bytes([message(subject="one"), message(subject="two")])
        )

        assert (result.messages_total, result.messages_new) == (2, 2)
        assert [m.subject for m in await mail.rows(MailMessage)] == ["one", "two"]
        [batch] = await mail.rows(MailBatch)
        assert (batch.messages_total, batch.letters_filed) == (2, 2)
        assert batch.status == "done" and batch.finished_at is not None

    async def test_an_overlapping_export_adds_only_what_is_new(
        self, mail: Mail
    ) -> None:
        """An export is re-run; the new file holds most of the old one. Each
        message lands once, on Message-ID, whatever file it came in."""
        old = message(subject="old", message_id="<old@example.com>")
        await mail.read(mbox_bytes([old]), "first.mbox")

        new = message(subject="new", message_id="<new@example.com>")
        result = await mail.read(mbox_bytes([old, new]), "second.mbox")

        assert (result.messages_new, result.messages_duplicate) == (1, 1)
        assert len(await mail.rows(MailMessage)) == 2

    async def test_one_message_twice_in_a_file_is_one_row(self, mail: Mail) -> None:
        """The same message under two labels: the lookup is per chunk, so
        the chunk has to remember what it filed itself."""
        twice = message(message_id="<same@example.com>")
        result = await mail.read(mbox_bytes([twice, twice]))

        assert (result.messages_new, result.messages_duplicate) == (1, 1)
        assert len(await mail.rows(MailMessage)) == 1

    async def test_a_file_that_is_not_mail_writes_nothing(self, mail: Mail) -> None:
        with pytest.raises(NotMailError):
            await mail.read(b"%PDF-1.4", "x.pdf")
        assert await mail.rows(MailBatch) == []

    async def test_a_run_that_stops_fails_its_batch_and_the_same_bytes_retry(
        self, mail: Mail, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A batch left 'processing' answers every later upload of the same
        bytes, so the file could never be read again (a real Postgres
        import, 2026-11-20). The run that stops says so, in the app's own
        words, and the next upload picks the batch back up."""
        data = mbox_bytes([message(subject="one"), message(subject="two")])
        filing = ingest._file_one

        async def broken(*args: Any, **kwargs: Any) -> MailMessage:
            raise RuntimeError("SELECT secret FROM somewhere")

        monkeypatch.setattr(ingest, "_file_one", broken)
        with pytest.raises(RuntimeError):
            await mail.read(data, "a.mbox")
        [batch] = await mail.rows(MailBatch)
        assert batch.status == "failed"
        assert batch.error and "SELECT" not in batch.error

        monkeypatch.setattr(ingest, "_file_one", filing)
        again = await mail.read(data, "a.mbox")

        assert again.batch_id == batch.id and again.messages_new == 2
        [batch] = await mail.rows(MailBatch)
        assert batch.status == "done" and batch.error is None


class TestAnAttachmentBecomesPaper:
    async def test_it_is_filed_dated_and_marked_as_mail(
        self, mail: Mail, dispatched: list[int]
    ) -> None:
        sent = datetime(2026, 8, 27, 9, 5, tzinfo=UTC)
        data = eml_bytes(
            message(sent=sent, attachments=[("statement.pdf", "application/pdf", PDF)])
        )
        result = await mail.read(data, "claim.eml")

        [paper] = await mail.papers()
        assert paper.title == "statement.pdf"
        assert paper.source == "mail" and paper.channel == "email"
        # The letter's own date, not the day it was imported.
        assert paper.document_date == sent.date()
        assert result.attachments_filed == 1

        [link] = await mail.rows(MailAttachment)
        assert link.document_id == paper.id and link.filename == "statement.pdf"
        # And it is read, as any upload is.
        assert dispatched == [paper.id]

    async def test_the_same_paper_on_two_messages_is_one_document(
        self, mail: Mail, dispatched: list[int]
    ) -> None:
        """A statement forwarded twice is one statement: filed once, both
        messages pointing at it, read once."""
        twice = [
            message(subject="first", attachments=[("s.pdf", "application/pdf", PDF)]),
            message(
                subject="forwarded", attachments=[("s.pdf", "application/pdf", PDF)]
            ),
        ]
        result = await mail.read(mbox_bytes(twice))

        [paper] = await mail.papers()
        assert paper.title == "s.pdf"
        assert len(await mail.rows(MailAttachment)) == 2
        assert (result.attachments_filed, result.attachments_duplicate) == (1, 1)
        assert dispatched == [paper.id]

    async def test_paper_already_filed_is_not_read_again(
        self, mail: Mail, dispatched: list[int]
    ) -> None:
        already = await DocumentService(mail.db).ingest(PDF, title="s.pdf")
        data = eml_bytes(message(attachments=[("s.pdf", "application/pdf", PDF)]))
        result = await mail.read(data, "x.eml")

        assert result.attachments_duplicate == 1
        [link] = await mail.rows(MailAttachment)
        assert link.document_id == already.id
        assert dispatched == []

    async def test_a_down_worker_never_fails_the_import(
        self, mail: Mail, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The bytes are the valuable thing: a read that cannot start is
        offered again from the document, never a lost import."""

        async def down(document_id: int, *, owner_user_id: Any, force: bool) -> str:
            raise ConnectionError("no worker")

        monkeypatch.setattr(dispatch, "start_extraction", down)
        data = eml_bytes(message(attachments=[("s.pdf", "application/pdf", PDF)]))

        result = await mail.read(data, "x.eml")

        assert result.attachments_filed == 1
        assert len(await mail.papers()) == 1


async def test_progress_reaches_the_label(mail: Mail) -> None:
    said: list[str] = []

    await mail.read(mbox_bytes([message(), message()]), report=said.append)

    # Before the work, with a count.
    assert any("2" in line for line in said), said


class TestTheMessageIsALetter:
    async def test_the_body_becomes_a_letter_already_read(
        self, mail: Mail, dispatched: list[int]
    ) -> None:
        sent = datetime(2026, 8, 27, 9, 5, tzinfo=UTC)
        data = eml_bytes(
            message(
                sender="Example Insurer <Claims@Insurer.Example>",
                subject="Your claim has been processed",
                body="Your claim was paid. Call 800-555-0100 with questions.",
                sent=sent,
            )
        )
        result = await mail.read(data, "claim.eml")

        [letter] = await mail.rows(Document)
        assert (letter.kind, letter.title) == (
            "letter",
            "Your claim has been processed",
        )
        assert letter.source == "mail" and letter.channel == "email"
        assert letter.document_date == sent.date()
        [page] = await mail.rows(DocumentPage)
        # Already read: the mail IS text, so there is nothing to hand a reader.
        assert (page.document_id, page.status, page.method) == (
            letter.id,
            "read",
            "mail",
        )
        lines = (page.text or "").splitlines()
        # The header is the letterhead: who wrote, about what, and when.
        assert lines[0] == "From: Example Insurer <claims@insurer.example>"
        assert "Your claim was paid." in (page.text or "")
        [row] = await mail.rows(MailMessage)
        assert row.document_id == letter.id
        assert result.letters_filed == 1
        assert dispatched == []

    async def test_an_empty_body_files_no_letter(self, mail: Mail) -> None:
        data = eml_bytes(
            message(body="", attachments=[("s.pdf", "application/pdf", PDF)])
        )
        result = await mail.read(data, "x.eml")
        assert result.letters_filed == 0
        assert [d.title for d in await mail.rows(Document)] == ["s.pdf"]


class TestTheSeam:
    """Who a sender is belongs to whatever consumes the messages (a contacts
    service), not to the import: each batch hands what it newly filed to
    every hook registered on ``register_messages_filed``, once."""

    async def test_a_registered_hook_is_given_the_new_messages(
        self, mail: Mail, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(ingest, "_filed_hooks", [])
        told: list[tuple[list[str], int | None]] = []

        async def hook(
            db: AsyncSession, rows: list[MailMessage], owner_user_id: int | None
        ) -> None:
            assert all(row.id is not None for row in rows)
            told.append(([row.message_id for row in rows], owner_user_id))

        ingest.register_messages_filed(hook)
        a = message(message_id="<a@example.com>")
        b = message(message_id="<b@example.com>")
        await mail.read(mbox_bytes([a, a, b]))

        assert told == [(["<a@example.com>", "<b@example.com>"], None)]

    async def test_a_services_mail_hooks_module_is_loaded_first(
        self, mail: Mail, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A hook registers in its own service's ``mail_hooks.py``, found on
        disk as tools and change types are: the worker, which files a
        queued import, imports nothing else of that service, so a hook
        registered anywhere else was never there to call."""
        monkeypatch.setattr(ingest, "_filed_hooks", [])
        told: list[str] = []

        async def hook(
            db: AsyncSession, rows: list[MailMessage], owner_user_id: int | None
        ) -> None:
            told.extend(row.message_id for row in rows)

        def discovered(package: Any, name: str) -> list[Any]:
            assert name == "mail_hooks"
            if hook not in ingest._filed_hooks:
                ingest.register_messages_filed(hook)
            return []

        monkeypatch.setattr(ingest, "import_modules_named", discovered)
        await mail.read(mbox_bytes([message(message_id="<a@example.com>")]))

        assert told == ["<a@example.com>"]

    async def test_a_failing_hook_never_fails_the_import(
        self, mail: Mail, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The messages are filed by then; a consumer that breaks is its
        own failure, logged, not the import's."""
        monkeypatch.setattr(ingest, "_filed_hooks", [])

        async def broken(
            db: AsyncSession, rows: list[MailMessage], owner_user_id: int | None
        ) -> None:
            raise RuntimeError("consumer down")

        ingest.register_messages_filed(broken)
        result = await mail.read(eml_bytes(message()), "x.eml")

        assert result.messages_new == 1
        [batch] = await mail.rows(MailBatch)
        assert batch.status == "done"
