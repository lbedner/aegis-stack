"""The split endpoints: carve a transaction into lines, and read them back.

Same harness as ``test_finance_endpoints.py``: the mounted router end to
end through ``authenticated_client``, rows seeded owner-scoped with
``acting_owner_user_id``.
"""

from datetime import date
from typing import Any, NamedTuple

from fastapi.testclient import TestClient
from httpx import Response
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.finance.service import FinanceService
from tests.services._finance_factories import seed_account, seed_txn

TRANSACTIONS = "/api/v1/finance/transactions"


class Run(NamedTuple):
    """A $76 purchase, filed under shopping."""

    at: str
    shopping: int
    food: int


@pytest.fixture
async def run(async_db_session: AsyncSession, acting_owner_user_id: int | None) -> Run:
    service = FinanceService(async_db_session)
    shopping = await service.get_or_create_category_from_hint("Shopping")
    food = await service.get_or_create_category_from_hint("Food:Groceries")
    account = await seed_account(service, owner_user_id=acting_owner_user_id)
    txn = await seed_txn(
        service,
        account.id,
        -7_600,
        date(2026, 8, 15),
        name="Target",
        category_id=shopping.id,
        owner_user_id=acting_owner_user_id,
    )
    return Run(f"{TRANSACTIONS}/{txn.id}/split", shopping.id, food.id)


def _split(client: TestClient, at: str, amount: int, food: int) -> Response:
    part = {"amount": amount, "category_id": food, "memo": "food"}
    return client.post(at, json={"parts": [part]})


def _row(client: TestClient) -> dict[str, Any]:
    """The one purchase, as the register shows it."""
    [row] = client.get(TRANSACTIONS).json()["items"]
    return row


def test_a_split_fills_the_difference_and_shows_on_its_row(
    authenticated_client: TestClient, run: Run
) -> None:
    answer = _split(authenticated_client, run.at, 2_500, run.food)

    assert answer.status_code == 200
    row = _row(authenticated_client)
    for lines in (answer.json()["items"], row["splits"]):
        assert [
            (line["amount"], line["category_id"], line["category"], line["memo"])
            for line in lines
        ] == [
            (-2_500, run.food, "Food:Groceries", "food"),
            (-5_100, run.shopping, "Shopping", None),
        ]
    assert (row["is_split"], row["amount"]) == (True, -7_600)


def test_a_split_undone_leaves_no_lines(
    authenticated_client: TestClient, run: Run
) -> None:
    _split(authenticated_client, run.at, 2_500, run.food)

    undone = authenticated_client.delete(run.at)

    assert (undone.status_code, undone.json()["removed"]) == (200, 2)
    row = _row(authenticated_client)
    assert (row["is_split"], row["splits"]) == (False, [])


def test_bad_split_requests_are_rejected(
    authenticated_client: TestClient, run: Run
) -> None:
    overflow = _split(authenticated_client, run.at, 9_999_999, run.food)
    missing = _split(authenticated_client, f"{TRANSACTIONS}/999999/split", 1, run.food)

    assert overflow.status_code == 400
    assert "exceed" in overflow.json()["detail"]
    assert missing.status_code == 404
