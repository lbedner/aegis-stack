"""Tests for manual + rule-based transaction categorization.

Covers ``categorize_transaction`` (manual pick, 404/wrong-owner miss) and
``suggest_categories`` (payee-precedent matching, no-history skip,
tied-precedent skip - and that it never writes, since it's a preview).
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account as _account
from tests.services._finance_factories import seed_txn as _txn


async def _settled(
    svc: FinanceService, account_id: int, name: str, *category_ids: int
) -> None:
    """A payment to ``name`` already filed under each category."""
    for day, category_id in enumerate(category_ids, start=1):
        past = await _txn(svc, account_id, -1000, date(2026, 6, day), name=name)
        await svc.categorize_transaction(
            past.id, category_id, owner_user_id=1, source="user"
        )


class TestCategorizeTransaction:
    @pytest.mark.asyncio
    async def test_manual_categorize_sets_source_and_flags(
        self, svc: FinanceService
    ) -> None:
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        txn = await _txn(svc, checking.id, -1200, date(2026, 7, 1), name="Trader Joes")

        result = await svc.categorize_transaction(
            txn.id, groceries.id, owner_user_id=1, source="user"
        )
        assert result is not None
        assert result.category_id == groceries.id
        assert result.category_source == "user"
        assert result.is_user_categorized is True
        assert result.is_reviewed is True

    @pytest.mark.asyncio
    async def test_missing_transaction_returns_none(self, svc: FinanceService) -> None:
        result = await svc.categorize_transaction(999999, 1, owner_user_id=1)
        assert result is None

    @pytest.mark.asyncio
    async def test_wrong_owner_cannot_categorize(self, svc: FinanceService) -> None:
        checking = await _account(svc, "Checking", "checking", "asset", owner_user_id=1)
        category = await svc.get_or_create_category_from_hint("Food:Groceries")
        txn = await _txn(svc, checking.id, -1200, date(2026, 7, 1), name="Trader Joes")

        result = await svc.categorize_transaction(txn.id, category.id, owner_user_id=2)
        assert result is None


class TestSuggestCategories:
    """``suggest_categories`` is a preview: it must never write. Applying an
    accepted suggestion is the caller's job, through the ordinary
    ``categorize_transaction`` (see TestCategorizeTransaction above)."""

    @pytest.mark.asyncio
    async def test_suggests_dominant_prior_category_by_payee_without_writing(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")

        # Two prior corrections agree on the payee's category...
        await _settled(svc, checking.id, "Trader Joes", groceries.id, groceries.id)
        # ...then a fresh, still-uncategorized transaction from the same payee.
        fresh = await _txn(
            svc, checking.id, -1500, date(2026, 7, 1), name="Trader Joes"
        )

        result = await svc.suggest_categories(owner_user_id=1)
        assert result.skipped == 0
        assert len(result.items) == 1
        suggestion = result.items[0]
        assert suggestion.transaction_id == fresh.id
        assert suggestion.category_id == groceries.id
        assert suggestion.category_name == groceries.name

        # A preview - the transaction itself must be untouched.
        await async_db_session.refresh(fresh)
        assert fresh.category_id is None
        assert fresh.category_source == "unset"

    @pytest.mark.asyncio
    async def test_no_history_is_skipped(self, svc: FinanceService) -> None:
        checking = await _account(svc)
        await _txn(svc, checking.id, -1500, date(2026, 7, 1), name="Brand New Payee")

        result = await svc.suggest_categories(owner_user_id=1)
        assert result.items == []
        assert result.skipped == 1

    @pytest.mark.asyncio
    async def test_tied_precedent_is_skipped_not_guessed(
        self, svc: FinanceService
    ) -> None:
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        other = await svc.get_or_create_category_from_hint("Shopping:General")
        await _settled(svc, checking.id, "Amazon", groceries.id, other.id)
        await _txn(svc, checking.id, -1500, date(2026, 7, 1), name="Amazon")

        result = await svc.suggest_categories(owner_user_id=1)
        assert result.items == []
        assert result.skipped == 1

    @pytest.mark.asyncio
    async def test_transaction_ids_scopes_the_sweep(self, svc: FinanceService) -> None:
        """A checkbox selection: candidates are narrowed to the given ids,
        but the precedent tally still draws on the owner's full history -
        a narrower selection isn't weaker evidence for the payees in it."""
        checking = await _account(svc)
        groceries = await svc.get_or_create_category_from_hint("Food:Groceries")
        coffee = await svc.get_or_create_category_from_hint("Food:Coffee")

        await _settled(svc, checking.id, "Trader Joes", groceries.id, groceries.id)
        await _settled(svc, checking.id, "Starbucks", coffee.id, coffee.id)
        joes_fresh = await _txn(
            svc, checking.id, -1500, date(2026, 7, 1), name="Trader Joes"
        )
        starbucks_fresh = await _txn(
            svc, checking.id, -600, date(2026, 7, 2), name="Starbucks"
        )

        result = await svc.suggest_categories(
            owner_user_id=1, transaction_ids=[joes_fresh.id]
        )
        assert [s.transaction_id for s in result.items] == [joes_fresh.id]
        assert result.skipped == 0

        result_both = await svc.suggest_categories(
            owner_user_id=1,
            transaction_ids=[joes_fresh.id, starbucks_fresh.id],
        )
        assert {s.transaction_id for s in result_both.items} == {
            joes_fresh.id,
            starbucks_fresh.id,
        }


class TestExcludedRowsStayOutOfTheQueue:
    """The Uncategorized queue is a work queue: rows waiting for a
    category that will change some figure. A row flagged out of reports
    can never change any figure, so putting it in the queue asks the user
    to do work that cannot matter - nine issuer-adjustment legs sat there
    nagging (confirmed live), and every future adjustment pair would
    rejoin the queue on arrival.
    """

    @pytest.mark.asyncio
    async def test_an_excluded_row_is_not_asked_about(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        card = await _account(svc, "Amex", "credit_card", "liability")
        excluded = await _txn(
            svc, card.id, 23_171, date(2026, 7, 17), name="Adj Redist Bal"
        )
        excluded.excluded_from_reports = True
        async_db_session.add(excluded)
        await _txn(svc, card.id, -1_500, date(2026, 7, 18), name="Coffee Cart")
        await async_db_session.flush()

        items, total = await svc.uncategorized_transactions(owner_user_id=1, limit=None)

        names = [t.name for t in items]
        assert "Coffee Cart" in names
        assert "Adj Redist Bal" not in names
        assert total == 1

    @pytest.mark.asyncio
    async def test_transfer_legs_are_not_asked_about_either(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        """Same reasoning: a paired card-payment leg is excluded from
        every figure, so categorizing it is busywork."""
        checking = await _account(svc)
        leg = await _txn(
            svc, checking.id, -190_000, date(2026, 7, 17), name="AMEX EPAYMENT"
        )
        leg.is_transfer = True
        leg.excluded_from_reports = True
        async_db_session.add(leg)
        await async_db_session.flush()

        _items, total = await svc.uncategorized_transactions(
            owner_user_id=1, limit=None
        )

        assert total == 0
