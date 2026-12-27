"""Tags on transactions: the user-defined flag.

The tables (``FinanceTag`` + ``FinanceTransactionTag``) predate this and
were only ever written by the Quicken import. These tests pin the service
surface that makes them a feature: attach and detach by hand, read them
back in batch (no per-row queries), and filter the register by one.

A "flag" is deliberately NOT a dedicated bit - it is whatever tag the
user invents ("Flagged", "Check with Sarah", "Tax 2026"), so one
mechanism covers follow-ups, trips, and audits alike.
"""

from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import FinanceTag
from app.services.finance.service import FinanceService
from tests._services import Finds
from tests.services._finance_factories import seed_account, seed_txn


@pytest.fixture
async def ids(svc: FinanceService) -> list[int]:
    """Three transactions."""
    account = await seed_account(svc)
    return [
        (await seed_txn(svc, account.id, -1_000, date(2026, 8, day))).id
        for day in (1, 2, 3)
    ]


async def _tagged(svc: FinanceService, ids: list[int]) -> list[list[str]]:
    by_txn = await svc.transaction_tags(ids)
    return [[tag.name for tag in by_txn[txn_id]] for txn_id in ids]


class TestListedTags(Finds):
    async def put(self, db: AsyncSession, place: Any) -> FinanceTag:
        name = f"Tag {await self.count(db, place)}"
        return await FinanceService(db).get_or_create_tag(name, owner_user_id=place)

    async def count(self, db: AsyncSession, place: Any) -> int:
        return len(await FinanceService(db).list_tags(owner_user_id=place))

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        tags = await FinanceService(db).list_tags(owner_user_id=place)
        return [tag.id for tag, _count in tags]

    async def test_they_carry_usage_counts(
        self, svc: FinanceService, ids: list[int]
    ) -> None:
        """The count is what makes the list a directory - which flags are
        live versus leftovers - and it must be batched, not per-tag."""
        await svc.tag_transactions(ids, "Flagged", owner_user_id=1)
        await svc.tag_transactions(ids[:1], "Tax 2026", owner_user_id=1)
        await svc.get_or_create_tag("Vacation", owner_user_id=1)

        tags = await svc.list_tags(owner_user_id=1)

        by_name = {t.name: count for t, count in tags}
        assert by_name == {"Flagged": 3, "Tax 2026": 1, "Vacation": 0}


async def test_tagging_attaches_and_untagging_removes_only_the_join_rows(
    svc: FinanceService, ids: list[int]
) -> None:
    """Re-flagging an already-flagged row must not blow up on the composite
    PK, and "flagged" lands ON "Flagged", not beside it. Removing a flag
    never deletes the tag itself or its other attachments."""
    first = await svc.tag_transactions(ids[:1], "Flagged", owner_user_id=1)
    assert await _tagged(svc, ids) == [["Flagged"], [], []]

    second = await svc.tag_transactions(ids[:2], "flagged", owner_user_id=1)
    assert second.id == first.id
    assert await _tagged(svc, ids) == [["Flagged"], ["Flagged"], []]

    assert await svc.untag_transactions(ids[:1], first.id, owner_user_id=1) == 1
    assert await _tagged(svc, ids) == [[], ["Flagged"], []]
    assert [t.name for t, _count in await svc.list_tags(owner_user_id=1)] == ["Flagged"]
