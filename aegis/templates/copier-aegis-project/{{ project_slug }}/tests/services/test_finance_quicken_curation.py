"""Quicken-export curation: categories and tags from CSV hints, and
promotion of streams the user's own categorization marks as bills.

A Quicken "All Transactions" report carries the user's category tree
("Bills & Utilities:Streaming:Television:Netflix") and tags on every row.
Dropping unknown hints (the old behavior) discards the user's curation;
these tests pin the new behavior: hints create categories + aliases, tags
become first-class tag rows, and recurring streams whose members live
under a bills-type category are promoted to subscriptions.
"""

from datetime import date

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.adapters.importers import imports
from app.services.finance.domains.detection import promote_curated_streams
from app.services.finance.models import (
    FinanceCategoryAlias,
    FinanceImportProfile,
    FinanceTag,
    FinanceTransaction,
    FinanceTransactionTag,
)
from app.services.finance.seeds.seed import CSV_IMPORT_PROFILES, DEFAULT_CURRENCIES
from app.services.finance.service import FinanceService
from tests._session import rows_of
from tests.services._finance_factories import seed_account, seed_stream, seed_txn

NETFLIX = "Bills & Utilities:Streaming:Television:Netflix"


class TestCategoryFromHint:
    async def test_paths_sharing_two_segments_share_one_category(
        self, svc: FinanceService, async_db_session: AsyncSession
    ) -> None:
        category = await svc.get_or_create_category_from_hint(NETFLIX)
        again = await svc.get_or_create_category_from_hint(
            "Bills & Utilities:Streaming:Music:Spotify"
        )

        assert category is not None and again is not None
        assert category.id == again.id
        assert category.name == "Bills & Utilities:Streaming"
        assert category.classification == "expense"
        # The full path resolves through the alias table from now on.
        assert await svc.resolve_category_alias(NETFLIX) == category.id
        aliases = await rows_of(async_db_session, FinanceCategoryAlias)
        assert [alias.category_id for alias in aliases] == [category.id] * 2

    async def test_income_paths_classify_as_income(self, svc: FinanceService) -> None:
        category = await svc.get_or_create_category_from_hint("Income:Paycheck")
        assert category is not None
        assert category.classification == "income"

    async def test_bracketed_transfer_hints_are_not_categories(
        self, svc: FinanceService
    ) -> None:
        assert await svc.get_or_create_category_from_hint("[TOTAL CHECKING]") is None


async def test_import_categorizes_and_tags_rows(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    db = async_db_session
    for currency in DEFAULT_CURRENCIES:
        await svc.get_or_create_currency(currency["code"])
    for profile in CSV_IMPORT_PROFILES:
        db.add(FinanceImportProfile(is_system=True, **profile))
    await db.flush()
    export = "\n".join(
        [
            '"","Split","Date","Payee/Security","Category","Tags","Amount","Account"',
            f'"","","7/6/2026","Netflix","{NETFLIX}","Family","-29.18","AMEX"',
            '"","","7/3/2026","Spotify","Bills & Utilities:Streaming","","-12.99","AMEX"',
        ]
    )

    result = await imports.import_file(
        db, owner_user_id=1, file_name="quicken.csv", file_bytes=export.encode()
    )

    assert result.rows_inserted == 2
    txns = {t.name: t for t in await rows_of(db, FinanceTransaction)}
    assert None not in {t.category_id for t in txns.values()}
    (tag,) = await rows_of(db, FinanceTag)
    assert tag.name == "Family"
    (link,) = await rows_of(db, FinanceTransactionTag)
    assert (link.tag_id, link.transaction_id) == (tag.id, txns["Netflix"].id)


@pytest.mark.parametrize(
    ("hint", "promoted"),
    [("Bills & Utilities:Television", True), ("Food:Groceries", False), (None, False)],
)
async def test_only_a_stream_filed_under_bills_becomes_a_subscription(
    hint: str | None,
    promoted: bool,
    svc: FinanceService,
    async_db_session: AsyncSession,
) -> None:
    account = await seed_account(svc)
    category = await svc.get_or_create_category_from_hint(hint) if hint else None
    stream = await seed_stream(
        svc,
        name="HBO Max",
        expected_amount=1_849,
        next_expected_date=date(2026, 8, 16),
        account_id=account.id,
    )
    stream.source = "derived"
    stream.is_user_confirmed = False
    stream.is_subscription = False
    for month in (5, 6, 7):
        txn = await seed_txn(
            svc,
            account.id,
            -1_849,
            date(2026, month, 16),
            name="HBO Max",
            category_id=category.id if category else None,
        )
        txn.recurring_stream_id = stream.id
    await async_db_session.flush()

    count = await promote_curated_streams(async_db_session, owner_user_id=1)

    assert (count, stream.is_subscription) == (int(promoted), promoted)
