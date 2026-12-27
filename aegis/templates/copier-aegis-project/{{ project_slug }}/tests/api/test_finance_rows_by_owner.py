"""A finance request that names a row by its id reaches the caller's own rows,
and is told of any other, someone else's or none at all, that it is not
there."""

from collections.abc import Callable
from datetime import date
from typing import Any, NamedTuple

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.models import (
    FinanceBudgetCategory,
    FinanceMerchant,
    FinanceRecurringStream,
    FinanceTransaction,
    FinanceTransactionSplit,
    FinanceTransactionTag,
    FinanceValuation,
)
from app.services.finance.service import FinanceService
from tests._crud import with_sign_in
from tests._session import in_turn, rows_of
from tests.services._finance_factories import seed_account, seed_stream, seed_txn

SOMEONE_ELSE = 1
KEPT = (
    FinanceBudgetCategory,
    FinanceMerchant,
    FinanceRecurringStream,
    FinanceTransaction,
    FinanceTransactionSplit,
    FinanceTransactionTag,
    FinanceValuation,
)


class Rows(NamedTuple):
    account: int
    transaction: int
    category: int
    payee: int
    tag: int
    bill: int


NOWHERE = Rows(*[999_999] * len(Rows._fields))

Ask = Callable[[Rows, Rows], tuple[str, str, Any]]

# What is asked with a row of the caller's, ``my``, and one that is not, ``its``.
ASKS: dict[str, Ask] = {
    "add past values": lambda my, its: (
        "POST",
        f"/accounts/{its.account}/valuations/bulk",
        {"text": "2026-08-01\t$100"},
    ),
    "tag": lambda my, its: (
        "POST",
        "/transactions/tags",
        {"transaction_ids": [its.transaction], "name": "Mine"},
    ),
    "untag": lambda my, its: (
        "DELETE",
        f"/transactions/{its.transaction}/tags/{its.tag}",
        None,
    ),
    "merge into": lambda my, its: (
        "POST",
        f"/merchants/{its.payee}/merge",
        {"source_ids": [my.payee]},
    ),
    "merge away": lambda my, its: (
        "POST",
        f"/merchants/{my.payee}/merge",
        {"source_ids": [its.payee]},
    ),
    "address a payee": lambda my, its: (
        "POST",
        "/payee-groups/assign",
        {"keys": ["SHOP"], "merchant_id": its.payee, "website_url": "example.com"},
    ),
    "assign a payee": lambda my, its: (
        "POST",
        "/transactions/assign-merchant",
        {"transaction_ids": [my.transaction], "merchant_id": its.payee},
    ),
    "assign a payee's category": lambda my, its: (
        "POST",
        "/transactions/assign-merchant",
        {
            "transaction_ids": [my.transaction],
            "merchant_id": my.payee,
            "category_id": its.category,
        },
    ),
    "give a payee a category": lambda my, its: (
        "PATCH",
        f"/merchants/{my.payee}",
        {"default_category_id": its.category},
    ),
    "how a payee is categorized": lambda my, its: (
        "GET",
        f"/merchants/{its.payee}/category-summary",
        None,
    ),
    "declare a bill on": lambda my, its: (
        "POST",
        "/recurring",
        {
            "name": "Water",
            "direction": "outflow",
            "frequency": "monthly",
            "expected_amount": 100,
            "next_expected_date": "2026-09-01",
            "account_id": its.account,
        },
    ),
    "categorize": lambda my, its: (
        "POST",
        f"/transactions/{my.transaction}/categorize",
        {"category_id": its.category},
    ),
    "split": lambda my, its: (
        "POST",
        f"/transactions/{my.transaction}/split",
        {"parts": [{"amount": 100, "category_id": its.category}]},
    ),
    "budget": lambda my, its: (
        "POST",
        "/budget/lines",
        {"category_id": its.category, "allocated_amount": 100},
    ),
    "decline a budget for": lambda my, its: (
        "POST",
        "/budget/suggestions/dismiss",
        {"category_ids": [its.category]},
    ),
    "declare a bill in": lambda my, its: (
        "POST",
        "/transactions/declare-recurring",
        {"transaction_ids": [my.transaction], "categories": {"any": its.category}},
    ),
    "categorize a bill": lambda my, its: (
        "PATCH",
        f"/recurring/{my.bill}",
        {"category_id": its.category},
    ),
    "categorize bills": lambda my, its: (
        "POST",
        "/recurring/categorize",
        {"stream_ids": [my.bill], "category_id": its.category},
    ),
    "pay a bill from": lambda my, its: (
        "PATCH",
        f"/recurring/{my.bill}",
        {"account_id": its.account},
    ),
}

asked = pytest.mark.parametrize("ask", ASKS.values(), ids=ASKS)


async def _rows(db: AsyncSession, owner: int | None) -> Rows:
    service = FinanceService(db)
    account = await seed_account(service, owner_user_id=owner)
    transaction = await seed_txn(
        service,
        account.id,
        -1_000,
        date(2026, 8, 1),
        name="SHOP",
        owner_user_id=owner,
    )
    category = await service.get_or_create_category_from_hint(
        f"Hobby of {owner}", owner_user_id=owner
    )
    payee = await service.create_merchant(f"Shop of {owner}", owner_user_id=owner)
    tag = await service.tag_transactions(
        [transaction.id], "Flagged", owner_user_id=owner
    )
    bill = await seed_stream(
        service,
        name="Rent",
        expected_amount=1_000,
        next_expected_date=date(2026, 9, 1),
        owner_user_id=owner,
    )
    await db.commit()
    assert category is not None
    return Rows(account.id, transaction.id, category.id, payee.id, tag.id, bill.id)


async def _is_not_there(
    client: TestClient, db: AsyncSession, ask: Ask, my: Rows, its: Rows
) -> None:
    async def kept() -> list[Any]:
        return [row.model_dump() for model in KEPT for row in await rows_of(db, model)]

    before = await kept()
    method, path, body = ask(my, its)

    answer = client.request(method, f"/api/v1/finance{path}", json=body)

    assert answer.status_code == 404, answer.text
    assert await kept() == before


@with_sign_in
@asked
@in_turn
@pytest.mark.asyncio
async def test_someone_elses_is_not_there(
    ask: Ask,
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    mine = await _rows(async_db_session, acting_owner_user_id)
    theirs = await _rows(async_db_session, SOMEONE_ELSE)

    await _is_not_there(authenticated_client, async_db_session, ask, mine, theirs)


@asked
@in_turn
@pytest.mark.asyncio
async def test_what_does_not_exist_is_not_there(
    ask: Ask,
    authenticated_client: TestClient,
    async_db_session: AsyncSession,
    acting_owner_user_id: int | None,
) -> None:
    mine = await _rows(async_db_session, acting_owner_user_id)

    await _is_not_there(authenticated_client, async_db_session, ask, mine, NOWHERE)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/accounts", {"account_type": "sock drawer", "classification": "asset"}),
        ("/accounts", {"account_type": "savings", "classification": "mine"}),
        (
            "/accounts",
            {"name": " ", "account_type": "savings", "classification": "asset"},
        ),
        ("/goals", {"name": " ", "target_amount": 100}),
        ("/envelopes", {"name": " "}),
        ("/budget/lines", {"allocated_amount": 100}),
        ("/budget/lines", {"payee_key": "SHOP", "allocated_amount": -1}),
    ],
)
def test_what_can_not_be_is_refused(
    path: str, body: dict[str, Any], authenticated_client: TestClient
) -> None:
    answer = authenticated_client.post(
        f"/api/v1/finance{path}", json={"name": "Rainy day"} | body
    )

    assert answer.status_code == 422, answer.text


def test_an_account_is_at_an_institution_there_is(
    authenticated_client: TestClient,
) -> None:
    answer = authenticated_client.post(
        "/api/v1/finance/accounts",
        json={
            "name": "Rainy day",
            "account_type": "savings",
            "classification": "asset",
            "institution_id": 999_999,
        },
    )

    assert answer.status_code == 404, answer.text


class TestInvestmentPreview:
    path = "/api/v1/finance/import-investments/preview"

    @with_sign_in
    def test_signed_out_nobody_reads_one(self, client: TestClient) -> None:
        answer = client.post(self.path, files={"file": ("a.tsv", b"", "text/plain")})

        assert answer.status_code == 401

    @pytest.mark.parametrize("held", [b"", b"no header here\n", b"Transaction Date\n", b"\xff"])
    def test_a_file_that_is_no_ledger_is_refused(
        self, held: bytes, authenticated_client: TestClient
    ) -> None:
        answer = authenticated_client.post(
            self.path, files={"file": ("a.tsv", held, "text/plain")}
        )

        assert answer.status_code == 422, answer.text
