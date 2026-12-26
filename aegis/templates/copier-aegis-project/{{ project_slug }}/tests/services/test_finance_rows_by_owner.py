"""Someone else's row is not there for the service either: the command line
and the agents' cards reach it with no route to check first."""

from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.domains.investments.loader import import_investment_activities
from app.services.finance.domains.writes import curation, structure
from app.services.finance.service import FinanceService
from app.services.finance.utils import UnknownRowError
from tests._session import in_turn
from tests.services._finance_factories import seed_account, seed_txn

ME, THEM = 1, 2
INTO: dict[str, Callable[[FinanceService, int], Awaitable[Any]]] = {
    "import": lambda svc, account: svc.import_file(
        owner_user_id=ME, file_name="a.qif", file_bytes=b"", account_id=account
    ),
    "preview": lambda svc, account: svc.preview_file(
        owner_user_id=ME, file_name="a.qif", file_bytes=b"", account_id=account
    ),
    "investments": lambda svc, account: import_investment_activities(
        svc.db, owner_user_id=ME, account_id=account, activities=[]
    ),
    "valuation": lambda svc, account: svc.upsert_valuation(
        owner_user_id=ME, account_id=account, as_of_date=date(2026, 8, 1), value=5
    ),
}


@pytest.mark.parametrize("put", INTO.values(), ids=INTO)
@pytest.mark.asyncio
async def test_nothing_goes_into_someone_elses_account(
    put: Callable[[FinanceService, int], Awaitable[Any]], svc: FinanceService
) -> None:
    theirs = await seed_account(svc, owner_user_id=THEM)

    with pytest.raises(UnknownRowError):
        await put(svc, theirs.id)


@in_turn
@pytest.mark.asyncio
async def test_a_card_says_nothing_of_someone_elses(
    svc: FinanceService, async_db_session: AsyncSession
) -> None:
    """A card names what an agent's proposal is about, before it is approved."""
    mine, theirs = [
        await seed_txn(
            svc,
            (await seed_account(svc, owner_user_id=owner)).id,
            -1_000,
            date(2026, 8, 1),
            owner_user_id=owner,
        )
        for owner in (ME, THEM)
    ]
    secret = await svc.get_or_create_category_from_hint("Secret", owner_user_id=THEM)
    await svc.tag_transactions([theirs.id], "Hidden", owner_user_id=THEM)
    split = {"parts": [{"amount": 100, "category_id": secret.id}]}

    cards = [
        await curation.categorize_describe(
            async_db_session,
            [curation.CategorizePayload(transaction_id=mine.id, category_id=secret.id)],
            ME,
        ),
        await curation.tag_describe(
            async_db_session,
            [curation.TagPayload(transaction_id=theirs.id, tag="New")],
            ME,
        ),
        await structure.split_describe(
            async_db_session,
            [structure.SplitChangePayload(transaction_id=mine.id, **split)],
            ME,
        ),
    ]

    assert "Secret" not in str(cards) and "Hidden" not in str(cards)
