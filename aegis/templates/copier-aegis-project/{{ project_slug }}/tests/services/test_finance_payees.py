"""Tests for managing payees directly, rather than as a side effect.

Until now the ONLY way to set a payee's website was the No payee tab's
group dialog, which also re-filed the transactions it was opened on - so
correcting a logo meant assigning rows you may not have wanted to touch,
and a payee whose backlog was already empty could not be edited at all.
These cover the direct path that replaces it.
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.detection import declare_recurring
from app.services.finance.models import FinanceMerchant, FinanceTransaction
from app.services.finance.service import FinanceService
from app.services.finance.utils import UnknownRowError
from tests.services._finance_factories import live_streams
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_payee_txn as _txn


async def _named(
    svc: FinanceService, payee: FinanceMerchant, descriptor: str, count: int
) -> list[FinanceTransaction]:
    """``count`` monthly payments of $10, given to ``payee``."""
    account = await _account(svc)
    txns = [
        await _txn(svc, account.id, descriptor, date(2026, month, 4), -1_000)
        for month in range(1, count + 1)
    ]
    await svc.assign_merchant([t.id for t in txns], payee.id, owner_user_id=1)
    return txns


async def _listed(svc: FinanceService) -> set[int | None]:
    return {m.id for m in await svc.list_merchants(owner_user_id=1)}


class TestUpdateMerchant:
    @pytest.mark.parametrize(
        ("change", "after"),
        [
            # Fixing a logo is not a filing decision.
            (
                {"website_url": "citizensbank.com"},
                ("Citizens", "citizensbank.com"),
            ),
            # A partial edit must not blank the fields it did not mention.
            ({"name": "Citizens Bank"}, ("Citizens Bank", "wrong.com")),
            # Distinct from omitting it: a deliberate "stop guessing from
            # this address".
            ({"website_url": ""}, ("Citizens", None)),
        ],
    )
    async def test_an_edit_changes_what_it_says_and_no_transaction(
        self,
        change: dict[str, str],
        after: tuple[str, str | None],
        svc: FinanceService,
        async_db_session: AsyncSession,
    ) -> None:
        payee = await svc.create_merchant(
            "Citizens", owner_user_id=1, website_url="wrong.com"
        )
        (txn,) = await _named(svc, payee, "CITIZENS BANK", 1)

        updated = await svc.update_merchant(payee.id, owner_user_id=1, **change)

        assert updated is not None
        assert (updated.name, updated.website_url) == after
        await async_db_session.refresh(txn)
        assert txn.merchant_id == payee.id

    async def test_a_payee_with_no_backlog_is_still_editable(
        self, svc: FinanceService
    ) -> None:
        """The old path needed unassigned transactions to exist before it
        would let you edit anything."""
        payee = await svc.create_merchant("Citizens", owner_user_id=1)

        updated = await svc.update_merchant(
            payee.id, website_url="citizensbank.com", owner_user_id=1
        )

        assert updated is not None
        assert updated.website_url == "citizensbank.com"

    async def test_an_unknown_payee_is_refused(self, svc: FinanceService) -> None:
        with pytest.raises(UnknownRowError):
            await svc.update_merchant(9_999, name="Nope", owner_user_id=1)

    @pytest.mark.parametrize(
        ("before", "name"),
        [
            # These normalize to the SAME key: the apostrophe is stripped
            # either way, so the common fix cannot desync anything.
            ("Mcdonald S", "McDonald's"),
            # This one changes the key. Left stale, the picker's "+ Create"
            # no longer finds this payee under its own name, and mints a
            # duplicate beside it.
            ("Joes", "Joe's Coffee"),
        ],
    )
    async def test_a_renamed_payee_is_found_by_its_new_name(
        self, before: str, name: str, svc: FinanceService
    ) -> None:
        payee = await svc.create_merchant(before, owner_user_id=1)

        await svc.update_merchant(payee.id, name=name, owner_user_id=1)
        again = await svc.create_merchant(name, owner_user_id=1)

        assert again.id == payee.id
        assert await _listed(svc) == {payee.id}


async def test_usage_is_what_runs_through_a_payee(svc: FinanceService) -> None:
    """Which payee is worth correcting is a function of how much money runs
    through it. One with none is absent rather than zero-filled: the caller
    defaults it."""
    payee = await svc.create_merchant("Acme", owner_user_id=1)
    await svc.create_merchant("Unused", owner_user_id=1)
    await _named(svc, payee, "ACME", 3)

    usage = await svc.merchant_usage(owner_user_id=1)

    assert usage == {
        payee.id: {"count": 3, "total_amount": -3_000, "last_date": date(2026, 3, 4)}
    }


async def test_the_register_filters_to_one_payee(svc: FinanceService) -> None:
    """The drill-down reads the register's own endpoint rather than slicing
    client-side - a busy payee here is over a thousand rows."""
    target = await svc.create_merchant("Target", owner_user_id=1)
    other = await svc.create_merchant("Starbucks", owner_user_id=1)
    mine = await _named(svc, target, "TARGET T-1234", 3)
    await _named(svc, other, "STARBUCKS", 1)

    rows, total = await svc.list_transactions(
        owner_user_id=1, merchant_id=target.id, page_size=500
    )

    assert total == 3
    assert {r.id for r in rows} == {t.id for t in mine}


class TestMergeMerchants:
    """Two payees for one merchant is the normal end state of naming things
    by hand - "Shop Rite" and "ShopRite" both exist here, 248 and 219
    transactions. Renaming one to match the other does NOT join them (they
    are still two rows), so merging has to be its own deliberate action.
    """

    @pytest.fixture
    async def keep(self, svc: FinanceService) -> FinanceMerchant:
        return await svc.create_merchant("Shop Rite", owner_user_id=1)

    @pytest.fixture
    async def drop(self, svc: FinanceService) -> FinanceMerchant:
        return await svc.create_merchant("ShopRite", owner_user_id=1)

    async def test_transactions_move_and_the_merged_payee_goes(
        self, svc: FinanceService, keep: FinanceMerchant, drop: FinanceMerchant
    ) -> None:
        await _named(svc, drop, "SHOPRITE 123", 3)
        await _named(svc, keep, "SHOP RITE", 1)

        moved = await svc.merge_merchants([drop.id], keep.id, owner_user_id=1)

        assert moved == 3
        usage = await svc.merchant_usage(owner_user_id=1)
        assert {payee: used["count"] for payee, used in usage.items()} == {keep.id: 4}
        assert await _listed(svc) == {keep.id}
        with pytest.raises(UnknownRowError):  # one no list shows
            await svc.update_merchant(drop.id, name="Shoprite", owner_user_id=1)

    @pytest.mark.parametrize(
        ("own", "kept"), [(None, "shoprite.com"), ("right.com", "right.com")]
    )
    async def test_a_website_is_inherited_only_when_the_survivor_lacks_one(
        self, own: str | None, kept: str, svc: FinanceService
    ) -> None:
        """Merging should not throw away the one piece of curation the
        loser had - but it must never overwrite the winner's."""
        winner, loser = [
            await svc.create_merchant(name, owner_user_id=1, website_url=url)
            for name, url in (("Shop Rite", own), ("ShopRite", "shoprite.com"))
        ]

        await svc.merge_merchants([loser.id], winner.id, owner_user_id=1)

        survivor = await svc.update_merchant(winner.id, owner_user_id=1)
        assert survivor is not None
        assert survivor.website_url == kept

    async def test_recurring_streams_follow_the_survivor(
        self,
        svc: FinanceService,
        async_db_session: AsyncSession,
        keep: FinanceMerchant,
        drop: FinanceMerchant,
    ) -> None:
        """A bill still pointing at a payee that no longer exists would
        lose its name and its icon."""
        txns = await _named(svc, drop, "SHOPRITE", 4)
        await declare_recurring(async_db_session, [txns[0].id], owner_user_id=1)

        await svc.merge_merchants([drop.id], keep.id, owner_user_id=1)

        streams = await live_streams(async_db_session)
        assert {s.merchant_id for s in streams} == {keep.id}

    async def test_a_merge_into_itself_is_a_no_op(
        self, svc: FinanceService, keep: FinanceMerchant
    ) -> None:
        """Into itself it would soft-delete the survivor and strand every
        transaction it just moved onto a deleted row."""
        assert await svc.merge_merchants([keep.id], keep.id, owner_user_id=1) == 0
        with pytest.raises(UnknownRowError):
            await svc.merge_merchants([keep.id], 9_999, owner_user_id=1)

        assert await _listed(svc) == {keep.id}
