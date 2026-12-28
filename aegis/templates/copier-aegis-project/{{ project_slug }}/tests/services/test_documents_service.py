"""Storing paper and finding it again.

The property the service is built around: ingest is idempotent, because
the storage key comes from the payload's own hash. A scanner that runs
twice, an email fetched again, and a user who double-clicks upload all
cost one document. What the routes show of it is in
``tests/api/test_documents_endpoints.py``.
"""

from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.storage import FilesystemStorage
from app.core.time import utcnow
from app.services.documents import DocumentService
from app.services.documents.models import Document, DocumentPage, DocumentSummary
from app.services.documents.queries import page_for
from tests._session import in_turn


@pytest.fixture
def svc(async_db_session: AsyncSession, files: FilesystemStorage) -> DocumentService:
    return DocumentService(async_db_session)


async def test_a_page_of_a_deleted_document_is_read_no_more(
    svc: DocumentService, async_db_session: AsyncSession
) -> None:
    doc = await svc.ingest(b"letter", title="RFI")
    async_db_session.add(DocumentPage(document_id=doc.id, page_number=1, status="read"))
    await async_db_session.flush()
    assert await page_for(async_db_session, doc.id, 1) is not None

    doc.deleted_at = utcnow()
    await async_db_session.flush()

    assert await page_for(async_db_session, doc.id, 1) is None


class TestIngest:
    async def test_two_people_holding_the_same_form_are_two_documents(
        self, svc: DocumentService
    ) -> None:
        """Dedupe is per owner: the identical blank form filed by two
        people is two filings, not one shared row."""
        mine = await svc.ingest(b"blank form", title="Form", owner_user_id=1)
        theirs = await svc.ingest(b"blank form", title="Form", owner_user_id=2)

        assert mine.id != theirs.id

    @pytest.mark.parametrize(
        ("data", "title", "kind", "why"),
        [
            (b"", "Nothing", "other", "content"),
            (b"bytes", "   ", "other", "title"),
            (b"bytes", "Thing", "invoice-ish", "kind"),
        ],
    )
    async def test_what_cannot_be_filed_says_why(
        self, svc: DocumentService, data: bytes, title: str, kind: str, why: str
    ) -> None:
        with pytest.raises(ValueError, match=why):
            await svc.ingest(data, title=title, kind=kind)

    async def test_the_documents_own_date_is_separate_from_arrival(
        self, svc: DocumentService
    ) -> None:
        """A letter dated the 27th can land in the following month's post."""
        doc = await svc.ingest(
            b"letter", title="RFI", document_date=date(2026, 8, 27), owner_user_id=1
        )

        assert doc.document_date == date(2026, 8, 27)
        assert doc.received_at is not None

    async def test_the_database_enforces_dedupe_not_just_the_read(
        self, svc: DocumentService
    ) -> None:
        """Ingest reads before it writes, and two concurrent uploads can
        both miss that read. The partial unique index is what makes the
        second one fail rather than duplicate."""
        first = await svc.ingest(b"same paper", title="Scan", owner_user_id=1)
        svc.db.add(Document(**first.model_dump(exclude={"id"})))

        with pytest.raises(IntegrityError, match="(?i)unique"):
            await svc.db.flush()


class TestRetiring:
    async def test_it_keeps_the_bytes(
        self, svc: DocumentService, files: FilesystemStorage
    ) -> None:
        """Another document may hold the same content, and an audit trail
        that loses its subject is not an audit trail."""
        doc = await svc.ingest(b"bytes", title="Old", owner_user_id=1)

        assert await svc.soft_delete(doc.id, owner_user_id=1) is True

        assert await files.get(doc.storage_key) == b"bytes"

    async def test_it_frees_the_content_to_be_refiled(
        self, svc: DocumentService
    ) -> None:
        """The unique index is partial: a soft-deleted document must not
        block filing the same paper again."""
        first = await svc.ingest(b"refiled", title="Old", owner_user_id=1)
        await svc.soft_delete(first.id, owner_user_id=1)

        second = await svc.ingest(b"refiled", title="New", owner_user_id=1)

        assert second.id != first.id


async def test_tags_are_counted_over_an_owners_live_documents(
    svc: DocumentService,
) -> None:
    for owner, title, labels in (
        (1, "A", ["medicaid"]),
        (1, "B", ["medicaid", "2026"]),
        (1, "Gone", ["medicaid", "old"]),
        (2, "Theirs", ["medicaid"]),
    ):
        doc = await svc.ingest(title.encode(), title=title, owner_user_id=owner)
        for label in labels:
            await svc.tag(doc.id, label)
        if title == "Gone":
            await svc.soft_delete(doc.id, owner_user_id=owner)

    counts = await svc.tag_counts(owner_user_id=1)

    assert counts == [("medicaid", 2), ("2026", 1)]


async def test_a_summary_is_of_what_is_live_and_how_much_it_weighs(
    svc: DocumentService,
) -> None:
    await svc.ingest(b"12345", title="A", kind="letter", owner_user_id=1)
    await svc.ingest(b"1234567", title="B", kind="letter", owner_user_id=1)
    await svc.ingest(b"1", title="C", kind="statement", owner_user_id=1)
    gone = await svc.ingest(b"xx", title="D", kind="form", owner_user_id=1)
    await svc.soft_delete(gone.id, owner_user_id=1)

    summary = await svc.summary(owner_user_id=1)

    assert summary == DocumentSummary(
        total=3, this_month=3, bytes=13, by_kind={"letter": 2, "statement": 1}
    )


async def test_an_empty_store_is_zeros_not_nulls(svc: DocumentService) -> None:
    summary = await svc.summary(owner_user_id=99)

    assert summary == DocumentSummary(total=0, this_month=0, bytes=0, by_kind={})


@in_turn
async def test_a_version_chain_cannot_loop_or_point_at_itself(
    svc: DocumentService,
) -> None:
    a = await svc.ingest(b"v1", title="v1", owner_user_id=1)
    b = await svc.ingest(b"v2", title="v2", owner_user_id=1)
    await svc.update(b.id, {"supersedes_id": a.id}, owner_user_id=1)

    for target, why in ((a.id, "itself"), (b.id, "loop"), (9999, "Unknown")):
        with pytest.raises(ValueError, match=why):
            await svc.update(a.id, {"supersedes_id": target}, owner_user_id=1)


async def test_the_tags_aggregate_counts_each_label(svc: DocumentService) -> None:
    """``documents.tags``: how many documents carry each label, never which."""
    from app.services.documents import aggregates

    for title, tags in (("One", ["tax"]), ("Two", ["tax", "2026"]), ("Three", [])):
        doc = await svc.ingest(title.encode(), title=title, owner_user_id=1)
        for tag in tags:
            await svc.tag(doc.id, tag)
    found = await aggregates.tags(svc.db, 30)

    assert found.by_tag == {"tax": 2, "2026": 1}
