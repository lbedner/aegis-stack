"""The finance API, end to end through the mounted router.

The file renders the same with and without sign-in: requests go through
``authenticated_client`` and rows are put in for ``acting_owner_user_id``
(``None`` with no one to sign in), or the scoped reads would hide them.
"""

from datetime import date, timedelta
import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from httpx import Response
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.finance import imports as import_routes
from app.core.time import utcnow
from app.services import change_queue
from app.services.finance.domains.ledger import networth
from app.services.finance.models import (
    FinanceAccount,
    FinanceIcon,
    FinanceImportProfile,
    FinanceLiabilityDetail,
    FinanceRecurringStream,
    FinanceTransaction,
    FinanceTransfer,
)
from app.services.finance.seeds.seed import CSV_IMPORT_PROFILES, DEFAULT_CURRENCIES
from app.services.finance.service import FinanceService
from app.services.finance.utils import current_date
from tests._change_queue import note_type
from tests._crud import Acts, Body, Creates, Deletes, Lists, Thing, Updates
from tests._jobs import wait_for_job
from tests._session import in_turn, opens, rows_of
from tests.services._finance_factories import seed_account, seed_stream, seed_txn

FINANCE = "/api/v1/finance"
ACCOUNTS = f"{FINANCE}/accounts"
CHANGES = "/api/v1/changes"
FIXTURES = Path(__file__).parent.parent / "services" / "finance" / "fixtures"


class Ledger:
    """Rows put straight in, for whoever the requests are from."""

    def __init__(self, db: AsyncSession, owner: int | None) -> None:
        self.db, self.owner, self.svc = db, owner, FinanceService(db)

    async def account(self, name: str = "Checking", **facts: Any) -> FinanceAccount:
        return await seed_account(self.svc, name, owner_user_id=self.owner, **facts)

    async def txn(
        self,
        account: FinanceAccount,
        amount: int,
        name: str = "row",
        *,
        on: date | None = None,
        category: Any = None,
        is_transfer: bool = False,
    ) -> FinanceTransaction:
        row = await seed_txn(
            self.svc,
            account.id,
            amount,
            on or current_date(),
            name=name,
            category_id=category and category.id,
            owner_user_id=self.owner,
        )
        row.is_transfer = is_transfer
        return row

    async def bill(
        self, name: str, amount: int, on: date = date(2026, 8, 15), **facts: Any
    ) -> FinanceRecurringStream:
        return await seed_stream(
            self.svc,
            name=name,
            expected_amount=amount,
            next_expected_date=on,
            owner_user_id=self.owner,
            **facts,
        )

    async def detected(
        self, name: str = "Dollar General", **facts: Any
    ) -> FinanceRecurringStream:
        """A rhythm the detector found: nobody has said it is a bill."""
        await self.svc.get_or_create_currency("usd")
        found: dict[str, Any] = {
            "owner_user_id": self.owner or 0,
            "name": name,
            "normalized_payee": name.upper(),
            "direction": "outflow",
            "frequency": "semi_monthly",
            "average_amount": 914,
            "amount_is_variable": True,
            "currency": "usd",
            "status": "mature",
            "source": "derived",
        }
        row = FinanceRecurringStream(**found | facts)
        self.db.add(row)
        await self.db.flush()
        return row

    async def category(self, name: str) -> Any:
        return await self.svc.get_or_create_category_from_hint(name)


@pytest.fixture
def ledger(async_db_session: AsyncSession, acting_owner_user_id: int | None) -> Ledger:
    return Ledger(async_db_session, acting_owner_user_id)


@pytest.fixture
def caller(authenticated_client: TestClient) -> TestClient:
    return authenticated_client


def ok(answer: Response, status: int = 200) -> Any:
    assert answer.status_code == status, answer.text
    return answer.json()


def shows(row: Body, **facts: Any) -> None:
    assert {name: row[name] for name in facts} == facts


class AnAccount(Thing):
    path = ACCOUNTS
    needs = {"name": "Rainy day", "account_type": "savings", "classification": "asset"}


HOUSE = {"name": "House", "account_type": "property", "classification": "asset"}
LOAN = {"name": "Mortgage", "account_type": "loan", "classification": "liability"}


class TestAccounts(AnAccount, Creates, Lists, Updates, Deletes):
    takes = {"current_balance": 65_900, "currency": "eur"}
    refuses = (
        {"name": " "},
        {"account_type": "sock drawer"},
        {"classification": "mine"},
    )
    changes = {"name": "Rainier day"}


class TestPropertyDetails(Updates):
    """How a property was bought, kept beside it."""

    path = ACCOUNTS
    needs = HOUSE
    changes = {
        "purchase_price": 285_000_00,
        "purchase_date": "2016-08-01",
        "down_payment": 57_000_00,
        "valuation_source": "appraisal",
        "valuation_as_of": "2026-08-01",
        "address_label": "House Bedner",
    }
    refuses = (
        {"purchase_price": 100, "down_payment": 101},
        {"valuation_source": "a hunch"},
    )

    def change(self, caller: TestClient, at: str, body: Body) -> Response:
        return caller.patch(f"{at}/property", json=body)

    def made(self, told: Any) -> Body:
        return told | (told["property"] or {})

    def _shown(self, answer: Response) -> dict[Any, Body]:
        return {n: self.made(row) for n, row in super()._shown(answer).items()}

    def test_only_a_property_has_them(self, caller: TestClient) -> None:
        cash = ok(caller.post(self.path, json=AnAccount.needs), 201)

        ok(self.change(caller, f"{self.path}/{cash['id']}", {"purchase_price": 1}), 400)


def test_a_loan_is_secured_by_a_property_until_it_is_not(caller: TestClient) -> None:
    house, loan = (ok(caller.post(ACCOUNTS, json=a), 201)["id"] for a in (HOUSE, LOAN))
    at = f"{ACCOUNTS}/{loan}/secured-by"

    linked = ok(
        caller.patch(at, json={"secured_by_account_id": house, "lien_position": 1})
    )
    rows = ok(caller.get(ACCOUNTS))["items"]
    unlinked = ok(caller.patch(at, json={"secured_by_account_id": None}))

    [kept] = [row["liability"] for row in rows if row["id"] == loan]
    assert [
        (lien["secured_by_account_id"], lien["lien_position"])
        for lien in (linked, kept, unlinked)
    ] == [(house, 1), (house, 1), (None, None)]


def test_a_lien_is_on_a_property(caller: TestClient) -> None:
    cash, loan = (
        ok(caller.post(ACCOUNTS, json=a), 201)["id"] for a in (AnAccount.needs, LOAN)
    )

    refused = caller.patch(
        f"{ACCOUNTS}/{loan}/secured-by",
        json={"secured_by_account_id": cash, "lien_position": 1},
    )

    assert "not a property" in ok(refused, 400)["detail"]


async def test_only_a_card_with_a_statement_shows_one(
    caller: TestClient, ledger: Ledger
) -> None:
    """One the institution says nothing of shows none, not an empty one."""
    card, _ = [
        await ledger.account(
            name, account_type="credit_card", classification="liability"
        )
        for name in ("Chase Card", "AMEX Card")
    ]
    statement: dict[str, Any] = {
        "last_statement_balance": 170_877,
        "minimum_payment_amount": 3_500,
        "is_overdue": False,
    }
    ledger.db.add(
        FinanceLiabilityDetail(
            owner_user_id=ledger.owner,
            account_id=card.id,
            liability_type="credit",
            next_payment_due_date=date(2026, 7, 15),
            **statement,
        )
    )

    rows = ok(caller.get(ACCOUNTS))["items"]

    shown = {row["name"]: row["liability"] for row in rows}
    assert shown["AMEX Card"] is None
    shows(shown["Chase Card"], next_payment_due_date="2026-07-15", **statement)


class InAnAccount(Creates):
    """Made in an account of the caller's."""

    def within(self, caller: TestClient) -> dict[str, Any]:
        return {"account_id": ok(caller.post(ACCOUNTS, json=HOUSE), 201)["id"]}


class TestValuations(InAnAccount):
    path = f"{ACCOUNTS}/{{account_id}}/valuations"
    needs = {"as_of_date": "2026-07-04", "value": 50_500_000}
    takes = {"source": "zillow", "note": "After the new roof"}
    refuses = ({"as_of_date": "someday"},)

    def test_a_day_has_one_and_the_balance_is_the_latest_days(
        self, caller: TestClient
    ) -> None:
        at, _ = self._places(caller)
        for day, value in ((4, 200), (4, 300), (1, 100)):
            sent = {"as_of_date": f"2026-07-0{day}", "value": value}
            self._made(caller, at, sent)

        assert [v["value"] for v in ok(caller.get(at))["items"]] == [100, 300]
        [account] = ok(caller.get(ACCOUNTS))["items"]
        assert account["current_balance"] == 300

    def test_a_pasted_series_says_where_it_is_from(self, caller: TestClient) -> None:
        at, _ = self._places(caller)
        pasted = "Date\tThis home\nAug 2026\t$711.2K\nJul 2026\t$708.5K\n"

        kept = caller.post(
            f"{at}/bulk",
            json={"text": pasted, "source": "zillow", "is_estimate": True},
        )

        assert ok(kept)["added"] == 2
        assert [v["source"] for v in ok(caller.get(at))["items"]] == ["zillow"] * 2
        [house] = ok(caller.get(ACCOUNTS))["items"]
        assert house["current_balance"] == 71_120_000  # the newest row

    def test_a_series_with_a_line_it_cannot_read_is_refused(
        self, caller: TestClient
    ) -> None:
        """Whole, saying which: 118 rows of 121 is a hole nobody sees."""
        at, _ = self._places(caller)

        bad = caller.post(f"{at}/bulk", json={"text": "Aug 2026\t$711.2K\nnonsense\n"})

        assert "nonsense" in ok(bad, 400)["detail"]


class TestHoldings(InAnAccount):
    path = f"{ACCOUNTS}/{{account_id}}/holdings"
    needs = {"ticker": "VTI", "quantity": 2.5}
    takes = {
        "name": "Total Market",
        "security_type": "etf",
        "as_of_date": "2026-07-04",
        "price": 30_125,
        "cost_basis": 60_000,
    }
    refuses = ({"ticker": " "}, {"quantity": "some"})


class TestSecurities(InAnAccount):
    """The catalog has no list of its own: one shows as what a holding is of."""

    path = f"{FINANCE}/securities"
    needs = {"ticker": "VTI"}
    takes = {"name": "Total Market", "security_type": "etf", "currency": "eur"}
    refuses = ({"ticker": " "},)
    listed_at = TestHoldings.path

    def test_what_is_created_reads_back_as_sent(self, caller: TestClient) -> None:
        at, holdings = self._places(caller)

        made = self._made(caller, at, self._all)
        held = ok(caller.post(holdings, json=TestHoldings.needs), 201)

        self._tells(made, self._all)
        assert (held["security_id"], held["name"]) == (made["id"], made["name"])

    @pytest.mark.skip(reason="a holding is what shows one: TestHoldings has it")
    def test_only_who_it_is_for_is_shown_it(self, caller: TestClient) -> None: ...


async def test_trades_are_every_accounts_newest_first(
    caller: TestClient, ledger: Ledger
) -> None:
    roth, ira = [
        await ledger.account(name, account_type="brokerage") for name in ("Roth", "IRA")
    ]
    for account, kind, day, amount in (
        (roth, "buy", 1, -150_000),
        (ira, "dividend", 15, 1_250),
    ):
        await ledger.svc.upsert_trade(
            owner_user_id=ledger.owner,
            account_id=account.id,
            trade_type=kind,
            trade_date=date(2026, 6, day),
            amount=amount,
        )

    trades = ok(caller.get(f"{FINANCE}/trades"))

    assert trades["total"] == 2
    assert [(t["type"], t["account_id"]) for t in trades["items"]] == [
        ("dividend", ira.id),
        ("buy", roth.id),
    ]


class ABill(Thing):
    path = f"{FINANCE}/recurring"
    needs = {
        "name": "Rent",
        "direction": "outflow",
        "frequency": "monthly",
        "expected_amount": 185_000,
        "next_expected_date": "2026-08-01",
    }
    takes = {"is_subscription": True}


class TestBills(ABill, Creates, Updates, Deletes):
    refuses = ({"name": " "}, {"direction": "sideways"}, {"frequency": "whenever"})
    changes = {
        "name": "Rent, new lease",
        "frequency": "quarterly",
        "expected_amount": 190_000,
        "next_expected_date": "2026-09-01",
    }

    def test_an_account_has_one_bill_of_a_name(self, caller: TestClient) -> None:
        account = caller.post(ACCOUNTS, json=AnAccount.needs).json()
        rent = self.needs | {"account_id": account["id"]}
        first = self._made(caller, self.path, rent)
        other = self._made(caller, self.path, rent | {"name": "Water"})
        at = f"{self.path}/{other['id']}"

        again = self.send(caller, self.path, rent)
        renamed = self.change(caller, at, {"name": "RENT"})
        caller.delete(f"{self.path}/{first['id']}")
        after = self.change(caller, at, {"name": "Rent"})

        assert (again.status_code, renamed.status_code) == (409, 409)
        assert after.json()["name"] == "Rent", "a deleted bill keeps its name"

    def test_one_typed_in_is_a_commitment_and_not_late_before_its_day(
        self, caller: TestClient
    ) -> None:
        soon = (current_date() + timedelta(days=14)).isoformat()
        self._made(caller, self.path, self.needs | {"next_expected_date": soon})

        [bill] = ok(caller.get(self.path))["items"]

        shows(bill, source="user", is_user_confirmed=True)
        shows(bill, staleness="fresh", last_date=None)
        # Null with no network to fetch one: tests/services/test_merchant_icon.py.
        assert "icon_b64" in bill


class TestMutedBill(ABill, Acts):
    action = "mute"
    leaves = {"is_muted": True}


class TestUnmutedBill(ABill, Acts):
    action = "unmute"
    leaves = {"is_muted": False}

    def ready(self, caller: TestClient, at: str) -> None:
        caller.post(f"{at}/mute")


class TestPausedBill(ABill, Acts):
    action = "pause"
    sends = {"until": "2026-12-01", "note": "Away"}
    leaves = {"paused_until": "2026-12-01", "pause_note": "Away"}


class TestResumedBill(ABill, Acts):
    action = "resume"
    leaves = {"paused_until": None, "pause_note": None}

    def ready(self, caller: TestClient, at: str) -> None:
        caller.post(f"{at}/pause", json=TestPausedBill.sends)


class TestDetectedBills:
    """What the detector found, and is found by again."""

    async def test_one_deleted_is_muted_too(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """Found again, it cannot come back loud."""
        bill = await ledger.detected()

        assert caller.delete(f"{ABill.path}/{bill.id}").status_code == 204

        await ledger.db.refresh(bill)
        assert (bill.deleted_at is not None, bill.is_muted) == (True, True)

    async def test_an_edit_pins_its_amount_and_keeps_its_payee_key(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """The key is how the detector finds it: a new one is a duplicate
        bill on the next pass."""
        bill = await ledger.detected()

        edited = ok(
            caller.patch(
                f"{ABill.path}/{bill.id}",
                json={"name": "DG store card", "expected_amount": 1_000},
            )
        )

        shows(edited, name="DG store card", expected_amount=1_000)
        shows(edited, amount_is_variable=False)
        await ledger.db.refresh(bill)
        assert bill.normalized_payee == "DOLLAR GENERAL"

    async def test_one_confirmed_is_a_commitment(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        bill = await ledger.detected()

        confirmed = ok(caller.post(f"{ABill.path}/{bill.id}/confirm"))

        assert confirmed["is_user_confirmed"] is True

    async def test_a_month_costs_its_commitments_only(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        await ledger.bill("Rent", 185_000)
        await ledger.detected()

        bills = ok(caller.get(ABill.path))

        shows(bills, total=2, monthly_cost=185_000)

    async def test_a_card_payment_is_listed_and_not_counted_again(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """The card's own charges already were. Money moved to savings is no
        bill at all."""
        cash = await ledger.account()
        await ledger.bill("Rent", 185_000)
        for name, kind, side in (
            ("Visa", "credit_card", "liability"),
            ("Savings", "savings", "asset"),
        ):
            to = await ledger.account(name, account_type=kind, classification=side)
            bill = await ledger.bill(name, 50_000)
            paid = await ledger.txn(cash, -50_000, name, is_transfer=True)
            landed = await ledger.txn(to, 50_000, name, is_transfer=True)
            paid.recurring_stream_id = bill.id
            ledger.db.add(
                FinanceTransfer(
                    from_transaction_id=paid.id,
                    to_transaction_id=landed.id,
                    match_method="rule",
                    status="confirmed",
                )
            )
        await ledger.db.flush()

        bills = ok(caller.get(ABill.path))

        listed = {bill["name"]: bill["is_payment"] for bill in bills["items"]}
        assert listed == {"Rent": False, "Visa": True}
        assert bills["monthly_cost"] == 185_000

    async def test_a_bill_wears_its_payees_icon_or_the_one_of_its_name(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        named = {"name": "Google", "website_url": "https://abc.example"}
        payee = ok(caller.post(TestPayees.path, json=named), 201)
        ledger.db.add_all(
            FinanceIcon(domain=domain, icon_b64=domain, fetched_at=utcnow())
            for domain in ("abc.example", "netflix.com")
        )
        bill = await ledger.bill("YOUTUBEPREMI", 1_399)
        bill.merchant_id = payee["id"]
        await ledger.bill("Netflix", 1_549)

        bills = ok(caller.get(ABill.path))["items"]

        assert {bill["name"]: bill["icon_b64"] for bill in bills} == {
            "YOUTUBEPREMI": "abc.example",
            "Netflix": "netflix.com",
        }

    async def test_one_long_past_due_is_stale_and_not_overdue(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        due = {"fresh": -5, "overdue": 20, "stale": 60}
        for name, days in due.items():
            await ledger.bill(name, 100, current_date() - timedelta(days=days))

        bills = ok(caller.get(ABill.path))["items"]

        assert {bill["name"]: bill["staleness"] for bill in bills} == {
            name: name for name in due
        }

    async def test_a_rescan_finds_what_repeats(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        for back in (65, 35, 5):
            day = current_date() - timedelta(days=back)
            await ledger.txn(account, -2_000, "Water Co", on=day)

        found = ok(caller.post(f"{ABill.path}/rescan"))

        shows(found, detected=1, pruned=0)
        [bill] = ok(caller.get(ABill.path))["items"]
        shows(bill, name="Water Co", frequency="monthly")

    async def test_several_are_filed_at_once(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        bills = [await ledger.bill(name, 100) for name in ("Rent", "Water")]
        home = await ledger.category("Home")
        at = f"{ABill.path}/categorize"
        sent = {"stream_ids": [bill.id for bill in bills], "category_id": home.id}

        done = ok(caller.post(at, json=sent))
        nothing = caller.post(at, json=sent | {"stream_ids": []})

        assert (done, nothing.status_code) == ({"updated": 2}, 422)
        listed = ok(caller.get(ABill.path))["items"]
        assert [bill["category_name"] for bill in listed] == ["Home", "Home"]

    async def test_the_balance_walks_through_commitments_and_not_rhythms(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        await ledger.account(current_balance=100_000)
        today = current_date()
        soon = today + timedelta(days=5)
        await ledger.detected(next_expected_date=soon)
        await ledger.detected("Refunds", direction="inflow", next_expected_date=soon)
        await ledger.bill(
            "Paycheck", 200_000, today + timedelta(days=1), direction="inflow"
        )
        await ledger.bill("Rent", 50_000, today + timedelta(days=3))

        # 40 days hold two monthly cycles of each.
        ahead = ok(caller.get(f"{ABill.path}/projection", params={"days": 40}))

        assert [(p["name"], p["balance"]) for p in ahead["points"]] == [
            ("Paycheck", 300_000),
            ("Rent", 250_000),
            ("Paycheck", 450_000),
            ("Rent", 400_000),
        ]
        shows(ahead, start_balance=100_000, end_balance=400_000)
        shows(ahead, total=4, upcoming_total=300_000)
        assert all({"account", "category"} <= p.keys() for p in ahead["points"])

    async def test_only_bills_with_a_likely_payment_are_up_for_review(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        citi = await ledger.bill("Citi", 9_977, date(2026, 8, 6), account_id=account.id)
        barren = await ledger.bill(
            "Patreon", 900, date(2026, 8, 1), account_id=account.id
        )
        payment = await ledger.txn(
            account,
            -11_790,
            "INTEREST CHARGED TO PUR",
            on=date(2026, 8, 7),
            category=await ledger.category("Fees"),
        )
        bank = ok(caller.post(TestPayees.path, json={"name": "Citibank"}), 201)
        citi.merchant_id = payment.merchant_id = bank["id"]
        await ledger.db.flush()

        asked = f"{citi.id},{barren.id},999999"
        queue = ok(caller.get(f"{ABill.path}/review-queue", params={"ids": asked}))

        [entry] = queue["items"]
        [found] = entry["candidates"]
        assert entry["stream_id"] == citi.id
        shows(found, id=payment.id, category="Fees", merchant="Citibank")
        alone = ok(caller.get(f"{ABill.path}/{citi.id}/match-candidates"))
        assert alone == {"items": [found], "total": 1}

    async def test_a_payment_matched_by_hand_moves_its_bill_on(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        citi = await ledger.bill("Citi", 9_977, date(2026, 8, 6), account_id=account.id)
        paid = await ledger.txn(account, -9_977, "CARD PMT", on=date(2026, 8, 6))
        sent = {"transaction_id": paid.id}

        moved = ok(caller.post(f"{ABill.path}/{citi.id}/attach", json=sent))
        unknown = caller.post(f"{ABill.path}/999999/attach", json=sent)

        shows(moved, id=citi.id, next_expected_date="2026-09-06")
        assert unknown.status_code == 404


class TestDeclaredBills:
    DECLARE = f"{FINANCE}/transactions/declare-recurring"

    async def test_it_does_what_its_preview_showed(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """The two ticked bring in the third of the same payee."""
        account = await ledger.account("Chase Checking")
        paid = [
            await ledger.txn(account, -2_000, "Water Co", on=date(2026, month, 5))
            for month in (6, 7, 8)
        ]
        asked = {"transaction_ids": [row.id for row in paid[:2]]}

        shown = ok(caller.post(f"{self.DECLARE}/preview", json=asked))
        made = ok(caller.post(self.DECLARE, json=asked))

        [bill] = shown["items"]
        shows(bill, name="Water Co", account_name="Chase Checking", selected_count=2)
        shows(bill, first_date="2026-06-05", last_date="2026-08-05")
        shows(bill, next_expected_date="2026-09-04", frequency="monthly")
        assert [(row["id"], row["name"]) for row in bill["members"]] == [
            (row.id, "Water Co") for row in paid
        ]
        assert shown["total_transactions"] == 3
        assert made == {"streams": 1, "transactions": 3, "reconciled": 0}

    def test_of_nothing_is_refused(self, caller: TestClient) -> None:
        answer = caller.post(self.DECLARE, json={"transaction_ids": []})

        assert answer.status_code == 422


class TestPayees(Creates, Updates):
    path = f"{FINANCE}/merchants"
    needs = {"name": "Aegis Stack"}
    takes = {"website_url": "aegis-stack.io"}
    refuses = ({"name": " "},)
    changes = {"name": "Aegis", "website_url": "example.com"}

    def test_a_rename_is_to_a_name_of_its_own(self, caller: TestClient) -> None:
        self._made(caller, self.path, {"name": "Aegis"})
        at, listed_at, made = self._whole(caller)

        for taken in ("AEGIS", None):
            assert self.change(caller, at, {"name": taken}).status_code == 422
        self._tells(self._kept(caller, listed_at, made), self._all)

    def test_a_group_is_not_named_nothing(self, caller: TestClient) -> None:
        answer = caller.post(
            f"{FINANCE}/payee-groups/assign", json={"keys": ["VENMO"], "name": " "}
        )

        assert answer.status_code == 422

    def test_two_of_one_merchant_are_merged(self, caller: TestClient) -> None:
        """Hand-naming ends up here, and a rename does not join them."""
        keep, drop = (
            self._made(caller, self.path, {"name": name})["id"]
            for name in ("Shop Rite", "ShopRite")
        )

        ok(caller.post(f"{self.path}/{keep}/merge", json={"source_ids": [drop]}))

        left = self._shown(caller.get(self.path))
        assert {n: row["transaction_count"] for n, row in left.items()} == {keep: 0}


class TestCategories(Creates):
    """The routes once resolved no owner, so one person's categories were
    in everyone's picker."""

    path = f"{FINANCE}/categories"
    needs = {"name": "Kids:Activities"}
    refuses = ({"name": "   "},)
    listed_at = f"{FINANCE}/categories/options"

    def test_a_near_duplicate_is_the_one_there_is(self, caller: TestClient) -> None:
        """Or a list typed by hand turns into 400 of them. A third part
        names a merchant, so it is folded back to two."""
        made = [
            self._made(caller, self.path, {"name": name})
            for name in (
                "Kids:Activities",
                "kids:  ACTIVITIES ",
                "Kids:Activities:Soccer Club",
            )
        ]

        assert made == [made[0]] * 3
        assert list(self._shown(caller.get(self.listed_at))) == [made[0]["id"]]


class TestTransactions:
    """The register: rows an import or a sync puts in."""

    @pytest.fixture
    async def ids(self, ledger: Ledger) -> list[int]:
        """Three purchases, on three days."""
        account = await ledger.account()
        return [
            (await ledger.txn(account, -1_000 * day, on=date(2026, 8, day))).id or 0
            for day in (1, 2, 3)
        ]

    def _tag(self, caller: TestClient, ids: list[int]) -> Body:
        sent = {"transaction_ids": ids, "name": "Flagged"}
        return ok(caller.post(f"{FINANCE}/transactions/tags", json=sent))

    def _tagged(self, caller: TestClient) -> list[tuple[str, int]]:
        tags = ok(caller.get(f"{FINANCE}/tags"))
        return [(tag["name"], tag["transaction_count"]) for tag in tags]

    def test_a_tag_shows_on_its_rows_and_finds_them(
        self, caller: TestClient, ids: list[int]
    ) -> None:
        tag = self._tag(caller, ids[:1])

        rows = ok(caller.get(f"{FINANCE}/transactions"))["items"]
        found = ok(caller.get(f"{FINANCE}/transactions", params={"tag_id": tag["id"]}))

        assert {row["id"]: [t["name"] for t in row["tags"]] for row in rows} == {
            ids[0]: ["Flagged"],
            ids[1]: [],
            ids[2]: [],
        }
        assert (found["total"], [row["id"] for row in found["items"]]) == (1, ids[:1])

    @pytest.mark.parametrize(
        ("asked", "total", "days"),
        [
            ({"page_size": 2}, 3, [3, 2]),
            ({"page_size": 2, "page": 2}, 3, [1]),
            # The days named count too.
            ({"from": "2026-08-02"}, 2, [3, 2]),
            ({"to": "2026-08-02"}, 2, [2, 1]),
        ],
    )
    def test_the_newest_of_a_window_come_a_page_at_a_time(
        self,
        caller: TestClient,
        ids: list[int],
        asked: Body,
        total: int,
        days: list[int],
    ) -> None:
        shown = ok(caller.get(f"{FINANCE}/transactions", params=asked))

        assert shown["total"] == total
        assert [row["id"] for row in shown["items"]] == [ids[day - 1] for day in days]

    def test_a_tag_taken_off_one_row_stays_on_the_rest(
        self, caller: TestClient, ids: list[int]
    ) -> None:
        tag = self._tag(caller, ids)
        before = self._tagged(caller)

        off = caller.delete(f"{FINANCE}/transactions/{ids[0]}/tags/{tag['id']}")

        assert ok(off) == {"removed": 1}
        assert (before, self._tagged(caller)) == ([("Flagged", 3)], [("Flagged", 2)])

    def test_those_deleted_leave_the_register(
        self, caller: TestClient, ids: list[int]
    ) -> None:
        gone = caller.post(
            f"{FINANCE}/transactions/delete",
            json={"transaction_ids": [*ids[:2], 999_999]},
        )

        assert ok(gone) == {"deleted": 2}
        left = ok(caller.get(f"{FINANCE}/transactions"))
        assert (left["total"], [row["id"] for row in left["items"]]) == (1, ids[2:])

    async def test_one_is_filed_by_hand(
        self, caller: TestClient, ledger: Ledger, ids: list[int]
    ) -> None:
        groceries = await ledger.category("Food:Groceries")
        sent = {"category_id": groceries.id}

        filed = ok(
            caller.post(f"{FINANCE}/transactions/{ids[0]}/categorize", json=sent)
        )
        missing = caller.post(f"{FINANCE}/transactions/999999/categorize", json=sent)

        shows(filed, category=groceries.name, category_source="user", **sent)
        assert missing.status_code == 404

    async def test_a_category_is_suggested_and_not_written(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        groceries = await ledger.category("Food:Groceries")
        past = await ledger.txn(account, -1_000, "Trader Joes", on=date(2026, 6, 1))
        await ledger.svc.categorize_transaction(
            past.id, groceries.id, owner_user_id=ledger.owner, source="user"
        )
        fresh = await ledger.txn(account, -1_500, "Trader Joes")

        offered = ok(caller.post(f"{FINANCE}/transactions/auto-categorize"))

        assert offered["skipped"] == 0
        assert [
            (s["transaction_id"], s["category_id"], s["category_name"])
            for s in offered["items"]
        ] == [(fresh.id, groceries.id, groceries.name)]
        await ledger.db.refresh(fresh)
        assert (fresh.category_id, fresh.category_source) == (None, "unset")


class TestUncategorized:
    @pytest.fixture
    async def accounts(self, ledger: Ledger) -> dict[str, FinanceAccount]:
        """Three rows in two accounts, one of them filed."""
        checking, savings = [await ledger.account(name) for name in ("Main", "Savings")]
        old = current_date() - timedelta(days=60)
        # The source app's own bucket: a check for no category alone calls
        # an import with a thousand rows in it clean.
        bucket = await ledger.category("Uncategorized")
        await ledger.txn(checking, -1_000, "Trader Joes")
        await ledger.txn(savings, -1_000, "Whole Foods", on=old, category=bucket)
        await ledger.txn(
            checking, -1_000, "Filed", category=await ledger.category("Food:Groceries")
        )
        return {"Main": checking, "Savings": savings}

    @pytest.mark.parametrize(
        ("asked", "names"),
        [
            ({}, {"Trader Joes", "Whole Foods"}),
            ({"q": "trader"}, {"Trader Joes"}),
            ({"from": "2026-09-22"}, {"Trader Joes"}),
            ({"account_ids": "Savings"}, {"Whole Foods"}),
        ],
    )
    def test_it_is_what_nothing_has_filed(
        self,
        caller: TestClient,
        accounts: dict[str, FinanceAccount],
        asked: dict[str, str],
        names: set[str],
    ) -> None:
        params = {
            name: accounts[value].id if name == "account_ids" else value
            for name, value in asked.items()
        }

        left = ok(caller.get(f"{FINANCE}/uncategorized", params=params))

        assert {row["name"] for row in left["items"]} == names
        assert left["total"] == len(names)

    @pytest.mark.usefixtures("accounts")
    async def test_no_accounts_is_none_of_them(self, ledger: Ledger) -> None:
        """Not no filter. Asked of the service: over HTTP an empty list
        drops out of the query."""
        found = await ledger.svc.uncategorized_transactions(
            owner_user_id=ledger.owner, account_ids=[]
        )

        assert found == ([], 0)


class TestReports:
    async def test_payees_rank_by_what_they_took(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        for name, amount in (
            ("Landlord", -180_000),
            ("Landlord", -20_000),
            ("Corner Store", -5_000),
            ("Employer", 500_000),
        ):
            await ledger.txn(account, amount, name)
        # The first of the thirty days, and the day before it.
        for ago in (30, 31):
            day = current_date() - timedelta(days=ago)
            await ledger.txn(account, -2_500, "Corner Store", on=day)
        # Money moved, and the most of it.
        await ledger.txn(account, -900_000, "Card Payment", is_transfer=True)

        top = ok(caller.get(f"{FINANCE}/payees", params={"days": 30, "limit": 5}))

        assert [
            (p["payee"], p["amount"], p["transaction_count"]) for p in top["items"]
        ] == [("Landlord", 200_000, 2), ("Corner Store", 7_500, 2)]

    async def test_a_month_is_what_came_in_and_what_was_spent(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """A card payment is neither, or the same dollars count twice."""
        account = await ledger.account()
        await ledger.txn(account, 500_000)
        await ledger.txn(account, -120_000)
        await ledger.txn(account, -99_999, is_transfer=True)
        await ledger.txn(account, -4_000, on=date(2026, 4, 1))

        months = ok(caller.get(f"{FINANCE}/cashflow", params={"months": 6}))

        # Quiet months too, oldest first, so the axis stays even.
        assert [m["month"] for m in months["items"]] == [
            f"2026-0{n}" for n in range(4, 10)
        ]
        assert months["total"] == 6
        assert months["items"][0]["expense"] == 4_000
        assert months["items"][-1] == {
            "month": "2026-09",
            "income": 500_000,
            "expense": 120_000,
            "net": 380_000,
        }

    @pytest.mark.parametrize(
        ("months", "oldest"),
        [
            (9, ["2026-01", "2026-02"]),
            (10, ["2025-12", "2026-01"]),
            (22, ["2024-12", "2025-01"]),
        ],
    )
    def test_the_months_go_back_over_a_new_year(
        self, caller: TestClient, months: int, oldest: list[str]
    ) -> None:
        asked = ok(caller.get(f"{FINANCE}/cashflow", params={"months": months}))

        shown = [m["month"] for m in asked["items"]]
        assert (len(shown), shown[:2], shown[-1]) == (months, oldest, "2026-09")

    async def test_a_category_shows_its_use_and_shows_unused(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        groceries = await ledger.category("Food & Dining:Groceries")
        salary = await ledger.category("Personal Income:Salary")
        await ledger.category("Pets:Grooming")
        for amount, category in (
            (-8_540, groceries),
            (-1_200, groceries),
            (500_000, salary),
        ):
            await ledger.txn(account, amount, category=category)

        ever = ok(caller.get(f"{FINANCE}/categories"))
        day = ok(caller.get(f"{FINANCE}/categories", params={"days": 1}))

        shown = {row["name"]: row for row in ever["items"]}
        # Signed, and income kept, as the spending breakdown does not.
        assert {
            name: (row["transaction_count"], row["total"])
            for name, row in shown.items()
        } == {
            "Food & Dining:Groceries": (2, -9_740),
            "Personal Income:Salary": (1, 500_000),
            "Pets:Grooming": (0, 0),
        }
        assert shown["Personal Income:Salary"]["classification"] == "income"
        assert shown["Pets:Grooming"]["last_used"] is None
        assert day["total"] == ever["total"]

    @pytest.mark.parametrize("month", ["not-a-month", "2026-13"])
    def test_a_month_that_is_none_is_refused(
        self, caller: TestClient, month: str
    ) -> None:
        answer = caller.get(f"{FINANCE}/spending/summary", params={"month": month})

        assert answer.status_code == 422

    async def test_net_worth_is_what_is_owned_less_what_is_owed(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        house = await ledger.account("House", account_type="property")
        await ledger.account(
            "Mortgage",
            account_type="loan",
            classification="liability",
            current_balance=30_000_000,
        )
        for day, value in ((24, 50_000_000), (27, 50_500_000)):
            sent = {"as_of_date": f"2026-09-{day}", "value": value}
            ok(caller.post(f"{ACCOUNTS}/{house.id}/valuations", json=sent), 201)
        await networth.recompute_snapshots(ledger.db, owner_user_id=ledger.owner)

        series = ok(caller.get(f"{FINANCE}/net-worth", params={"days": 90}))

        assert series[-1]["net_worth_amount"] == 20_500_000

    async def test_health_counts_the_accounts(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        empty = ok(caller.get(f"{FINANCE}/health"))
        await ledger.account()

        health = ok(caller.get(f"{FINANCE}/health"))

        shows(empty, accounts=0, connections=0, status="ok")
        shows(health, accounts=1, status="ok")

    async def test_the_overview_says_what_each_route_does(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account(current_balance=500_000)
        await ledger.txn(account, -4_000, "Deli", on=date(2026, 9, 1))
        await ledger.txn(account, -12_345, "Groceries Run")

        overview = ok(caller.get(f"{FINANCE}/overview", params={"preview_limit": 1}))

        assert overview.keys() == {
            "accounts",
            "net_worth",
            "cashflow",
            "top_payees",
            "projection",
            "recent_transactions",
            "uncategorized",
            "spending",
        }
        assert overview["accounts"] == ok(caller.get(ACCOUNTS))
        assert [t["name"] for t in overview["recent_transactions"]["items"]] == [
            "Groceries Run"
        ]
        # The whole backlog's count, not the preview's.
        assert len(overview["uncategorized"]["items"]) == 1
        assert overview["uncategorized"]["total"] == 2
        assert overview["cashflow"]["items"], "a quiet month still shows"


class TestBudget:
    @in_turn
    async def test_a_line_is_a_limit_on_a_category(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        groceries = await ledger.category("Food:Groceries")
        first = current_date().replace(day=1)
        await ledger.txn(account, -6_000, on=first, category=groceries)
        sent = {"category_id": groceries.id, "allocated_amount": 5_000}

        line = ok(caller.post(f"{FINANCE}/budget/lines", json=sent))
        buckets = ok(caller.get(f"{FINANCE}/budget/summary"))["buckets"]
        at = f"{FINANCE}/budget/lines/{line['id']}"
        gone = [caller.delete(at).status_code for _ in range(2)]

        shows(line, spent_amount=6_000, status="critical", **sent)
        [flexible] = [b["lines"] for b in buckets if b["name"] == "flexible"]
        assert [row["id"] for row in flexible] == [line["id"]]
        assert gone == [204, 404]

    async def test_a_line_is_on_a_category_or_a_payee_and_not_below_nothing(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        groceries = await ledger.category("Food:Groceries")
        payee = {"payee_key": "STARBUCKS"}

        refused = [
            caller.post(f"{FINANCE}/budget/lines", json={"allocated_amount": 100} | on)
            for on in ({"category_id": groceries.id} | payee, {}, payee | {"allocated_amount": -1})
        ]

        assert [answer.status_code for answer in refused] == [422] * 3

    @pytest.mark.parametrize("month", [202600, 202613])
    async def test_a_month_that_does_not_exist_is_refused(
        self, caller: TestClient, ledger: Ledger, month: int
    ) -> None:
        groceries = await ledger.category("Food:Groceries")
        line = {"category_id": groceries.id, "allocated_amount": 5_000}
        on = {"params": {"month": month}}

        refused = [
            caller.get(f"{FINANCE}/budget/summary", **on),
            caller.post(f"{FINANCE}/budget/lines", json=line, **on),
        ]

        assert [answer.status_code for answer in refused] == [422] * 2
        assert all("YYYYMM" in answer.text for answer in refused)

    async def test_a_line_can_be_set_for_a_month_by_number(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        groceries = await ledger.category("Food:Groceries")
        line = {"category_id": groceries.id, "allocated_amount": 5_000}
        on = {"params": {"month": 202612}}

        ok(caller.post(f"{FINANCE}/budget/lines", json=line, **on))

        assert ok(caller.get(f"{FINANCE}/budget/summary", **on))["period_month"] == 202612

    async def test_a_wish_in_words_is_a_limit_on_a_payee(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        for day in (1, 8, 15, 22):
            await ledger.txn(account, -600, "Starbucks", on=date(2026, 7, day))

        wish = {"text": "I wanna cut back on Starbucks"}
        read = ok(caller.post(f"{FINANCE}/budget/goal", json=wish))

        shows(read, matched=True, target_type="payee", payee_key="STARBUCKS")
        assert read["suggested_limit"] == round(read["baseline_monthly"] * 0.5)

    def test_a_wish_about_nothing_known_matches_nothing(
        self, caller: TestClient
    ) -> None:
        wish = {"text": "gibberish with no history behind it"}

        read = ok(caller.post(f"{FINANCE}/budget/goal", json=wish))

        shows(read, matched=False, category_id=None, payee_key=None)

    async def test_the_header_says_what_its_figures_are_made_of(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        await ledger.bill(
            "Paycheck",
            500_000,
            date(2026, 9, 1),
            direction="inflow",
            account_id=account.id,
        )
        # In two months: seen in one, it is a one-off and not a rate.
        for month in (6, 7):
            await ledger.txn(account, -9_000, "Cash", on=date(2026, month, 2))

        behind = ok(caller.get(f"{FINANCE}/budget/stat-details"))

        assert [(r["label"], r["value"]) for r in behind["income"]] == [
            ("Paycheck", 500_000)
        ]
        assert behind["bills"] == []
        assert behind["everything_else"][0]["label"] == "Uncategorized"
        assert behind["window_start"] < behind["window_end"]

    async def test_the_months_ahead_each_say_their_sums(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account()
        await ledger.bill(
            "Paycheck", 500_000, direction="inflow", account_id=account.id
        )

        ahead = ok(caller.get(f"{FINANCE}/budget/outlook", params={"months": 4}))

        assert ahead["total"] == 4
        month = ahead["items"][1]
        assert month["income_due"] == 500_000
        sums = {"bills_due", "budgets", "goals", "envelopes", "month_net"}
        assert month.keys() >= {"period_month", *sums}

    async def test_a_month_short_offers_to_pause_a_goal(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """The one trim that is not a category: its shape once failed the
        whole summary."""
        account = await ledger.account()
        await ledger.bill("Rent", 200_000, date(2026, 9, 1), account_id=account.id)
        await ledger.svc.create_virtual_goal(
            owner_user_id=ledger.owner,
            name="Vacation",
            target_amount=300_000,
            monthly_contribution=25_000,
        )

        trims = ok(caller.get(f"{FINANCE}/budget/summary"))["trims"]

        paused = [t for t in trims if t.get("kind") == "pause_goal"]
        assert [(t["label"], t["recovered"]) for t in paused] == [("Vacation", 25_000)]


class AGoal(Thing):
    path = f"{FINANCE}/goals"
    needs = {"name": "Vacation", "target_amount": 300_000}
    takes = {
        "target_date": "2027-06-01",
        "monthly_contribution": 25_000,
        "priority": 5,
        "auto_contribute": True,
    }
    id_key = "account_id"


class TestGoals(AGoal, Creates, Updates, Deletes):
    refuses = (
        {"name": " "},
        {"target_amount": 0},
        {"account_id": 1},
        {"contribution_kind": "percent_income"},  # of how much?
        {"target_rule": "months_of_expenses"},  # how many?
    )
    changes = {
        "target_amount": 400_000,
        "priority": 1,
        "status": "paused",
        "monthly_contribution": 20_000,
        "auto_contribute": False,
    }

    async def _paid(self, ledger: Ledger, amount: int) -> None:
        account = await ledger.account()
        await ledger.bill("Paycheck", amount, direction="inflow", account_id=account.id)

    def test_what_one_starts_as(self, caller: TestClient) -> None:
        goal = self._made(caller, self.path, self.needs)
        by_june = self._made(
            caller,
            self.path,
            {**self.needs, "name": "June", "target_date": "2027-06-01"},
        )

        shows(goal, funding="virtual", status="active", balance=0, progress=0.0)
        shows(goal, target_rule="fixed", target_factor=None)
        shows(goal, auto_contribute=False)  # asked for, never assumed
        shows(goal, monthly_need=0, eta=None)  # never, at no rate
        assert by_june["monthly_need"] > 0
        # Its account is no account of the owner's.
        assert ok(caller.get(ACCOUNTS))["total"] == 0

    def test_one_paused_asks_for_nothing(self, caller: TestClient) -> None:
        at, _, goal = self._whole(caller)

        bad = self.change(caller, at, {"status": "vibing"})
        paused = ok(self.change(caller, at, {"status": "paused"}))

        assert bad.status_code == 422
        assert goal["eta"] is not None  # at a rate, a date
        assert (goal["monthly_need"] > 0, paused["monthly_need"]) == (True, 0)

    async def test_a_linked_one_is_the_account_itself(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """Paid into by real transfers only, and left behind when the goal
        goes."""
        savings = await ledger.account("CHASE SAVINGS", current_balance=65_900)
        at = f"{self.path}/{savings.id}"

        linked = self._made(
            caller, self.path, {"account_id": savings.id, "target_amount": 100_000}
        )
        paid = caller.post(f"{at}/contribute", json={"amount": 5_000})
        gone = caller.delete(at)

        shows(linked, funding="linked", name="CHASE SAVINGS", balance=65_900)
        assert (paid.status_code, gone.status_code) == (400, 204)
        assert ok(caller.get(self.path))["total"] == 0
        assert [a["name"] for a in ok(caller.get(ACCOUNTS))["items"]] == [
            "CHASE SAVINGS"
        ]

    async def test_one_may_ask_for_a_share_of_income_or_what_is_left(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        await self._paid(ledger, 820_000)
        tenth = {"contribution_kind": "percent_income", "contribution_pct_bps": 1_000}

        retire = self._made(
            caller, self.path, {"name": "Retire", "target_amount": 10_000_000} | tenth
        )
        paused = ok(
            self.change(
                caller, f"{self.path}/{retire['account_id']}", {"status": "paused"}
            )
        )
        left = self._made(
            caller,
            self.path,
            {
                "name": "Snowball",
                "target_amount": 500_000,
                "contribution_kind": "surplus",
            },
        )

        shows(retire, monthly_need=82_000, **tenth)
        assert retire["eta"] is not None
        shows(paused, **tenth)
        # The only one going takes it all, up to its target.
        shows(left, contribution_kind="surplus", monthly_need=500_000)

    async def test_the_budget_counts_what_they_ask(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """The answer's schema once dropped the total the net was less by."""
        await self._paid(ledger, 1_000_000)
        self._made(caller, self.path, self.needs | {"monthly_contribution": 27_273})

        stats = ok(caller.get(f"{FINANCE}/budget/summary"))["stats"]

        shows(stats, goals_total=27_273, goals_count=1, month_net=1_000_000 - 27_273)


class TestGoalPaidInto(AGoal, Acts):
    action = "contribute"
    sends = {"amount": 120_000}
    leaves = {"balance": 120_000, "progress": 0.4}


class TestGoalsOfSomeMonths:
    """A goal of so many months of expenses, worked out on every read: it
    moves when the bills do."""

    rule = {"target_rule": "months_of_expenses", "target_factor": 3}

    def _fund(self, caller: TestClient, **more: Any) -> Response:
        return caller.post(AGoal.path, json={"name": "Fund"} | self.rule | more)

    async def test_it_is_sized_by_the_bills_and_moves_with_them(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        await ledger.bill("Rent", 300_000)
        asked = {"rule": "months_of_expenses", "factor": 3}

        shown = ok(caller.get(f"{AGoal.path}/target-preview", params=asked))
        made = ok(self._fund(caller), 201)
        fixed = ok(caller.post(AGoal.path, json=AGoal.needs), 201)
        await ledger.bill("Car", 50_000)
        now = {g["account_id"]: g for g in ok(caller.get(AGoal.path))["items"]}

        assert shown == {"expenses": 300_000, "target_amount": 900_000, "scope": []}
        shows(made, target_amount=900_000, **self.rule)
        shows(now[made["account_id"]], target_amount=1_050_000, progress=0.0)
        assert now[fixed["account_id"]]["target_amount"] == 300_000

    def test_with_no_bills_to_size_it_by_it_is_refused(
        self, caller: TestClient
    ) -> None:
        """Or it is for nothing, and reads as reached."""
        assert "bills" in ok(self._fund(caller), 400)["detail"]

    def test_a_rule_there_is_none_of_has_no_preview(self, caller: TestClient) -> None:
        """An answer of nothing would read as no bills to size it by."""
        asked = {"rule": "vibes", "factor": 3}

        answer = caller.get(f"{AGoal.path}/target-preview", params=asked)

        assert answer.status_code == 422

    async def test_a_fixed_one_may_turn_into_one_and_back(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        await ledger.bill("Rent", 300_000)
        made = ok(caller.post(AGoal.path, json=AGoal.needs), 201)
        at = f"{AGoal.path}/{made['account_id']}"

        turned = ok(caller.patch(at, json=self.rule))
        fixed = {"target_rule": "fixed", "target_amount": 500_000}
        back = ok(caller.patch(at, json=fixed))

        assert [(g["target_amount"], g["target_factor"]) for g in (turned, back)] == [
            (900_000, 3),
            (500_000, None),
        ]

    @in_turn
    async def test_it_may_count_some_accounts_bills_only(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        ours, other = [await ledger.account(name) for name in ("Ours", "Other")]
        await ledger.bill("Rent", 300_000, account_id=ours.id)
        await ledger.bill("Not ours", 900_000, account_id=other.id)

        funds = [
            ok(self._fund(caller, name=name, **scope), 201)
            for name, scope in (
                ("Emergency", {"target_scope": [ours.id]}),
                ("Everything", {}),
            )
        ]

        assert [(f["target_amount"], f["target_scope"]) for f in funds] == [
            (900_000, [ours.id]),
            (3_600_000, []),
        ]


class AnEnvelope(Thing):
    """Money set aside, with no finish line."""

    path = f"{FINANCE}/envelopes"
    needs = {"name": "Allowance"}
    takes = {"monthly_credit": 4_000, "cadence": "weekly"}
    id_key = "account_id"


class TestEnvelopes(AnEnvelope, Creates, Updates, Deletes):
    refuses = ({"name": " "}, {"monthly_credit": -1})
    changes = {"monthly_credit": 5_000, "cadence": "monthly", "auto_credit": True}

    def test_one_starts_empty_and_is_no_account(self, caller: TestClient) -> None:
        made = self._made(caller, self.path, self.needs)

        shows(made, balance=0, auto_credit=False)
        assert ok(caller.get(ACCOUNTS))["total"] == 0


class TestEnvelopePaidInto(AnEnvelope, Acts):
    action = "credit"
    sends = {"amount": 4_000, "note": "August"}
    leaves = {"balance": 4_000}


class TestEnvelopeSpentFrom(AnEnvelope, Acts):
    """More than is in it: what is owed shows."""

    action = "spend"
    sends = {"amount": 5_250, "note": "Roblox splurge"}
    leaves = {"balance": -1_250}

    def ready(self, caller: TestClient, at: str) -> None:
        caller.post(f"{at}/credit", json=TestEnvelopePaidInto.sends)


QIF, QFX = "sample_quicken.qif", "sample_chase.qfx"
LEDGER = "optum_hsa_sample.tsv"


def upload(
    caller: TestClient,
    name: str,
    to: str = "import",
    data: bytes | None = None,
    **asked: Any,
) -> Response:
    file = (name, (FIXTURES / name).read_bytes() if data is None else data)
    return caller.post(f"{FINANCE}/{to}", files={"file": file}, params=asked)


class TestImports:
    @pytest.fixture
    async def account_id(self, ledger: Ledger) -> int:
        return (await ledger.account("Chase Checking")).id or 0

    @pytest.fixture
    def _jobs_here(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(import_routes, "_job_session", opens(async_db_session))

    def test_a_preview_writes_nothing_and_the_import_does_as_it_said(
        self, caller: TestClient, account_id: int
    ) -> None:
        def preview() -> Body:
            return ok(upload(caller, QIF, "import/preview", account_id=account_id))

        first = preview()
        before = ok(caller.get(f"{FINANCE}/import/batches"))
        done = ok(upload(caller, QIF, account_id=account_id))
        again = preview()

        shows(first, identical_batch_id=None, inserts_by_account={"Chase Checking": 8})
        shows(first, rows_inserted=8, rows_updated=0, rows_error=0)
        shows(first, insert_date_start="2026-07-01", insert_date_end="2026-07-08")
        assert (before, done["rows_inserted"]) == ([], 8)
        assert again["identical_batch_id"] == done["batch_id"]
        rows = ok(
            caller.get(f"{FINANCE}/transactions", params={"account_id": account_id})
        )["items"]
        days = [row["date"] for row in rows]
        assert (len(rows), days) == (8, sorted(days, reverse=True))

    @pytest.mark.parametrize("by_hand", [True, False])
    async def test_a_preview_says_what_an_edit_would_change(
        self, by_hand: bool, caller: TestClient, ledger: Ledger, account_id: int
    ) -> None:
        """A category set by hand stays, and is counted."""
        ok(upload(caller, QIF, account_id=account_id))
        rows = await rows_of(ledger.db, FinanceTransaction)
        [coffee] = [row for row in rows if row.name == "Blue Bottle Coffee"]
        if by_hand:
            coffee.category_source = "user"
            await ledger.db.flush()
        data = (FIXTURES / QIF).read_bytes().replace(b"Coffee", b"Cafe")
        data = data.replace(b"Mmorning\nLDining", b"Mmorning\nLCoffee Shops")

        shown = ok(
            upload(caller, QIF, "import/preview", data=data, account_id=account_id)
        )

        [edit] = shown["edits"]
        shows(edit, transaction_id=coffee.id, category_kept=by_hand)
        shows(shown, rows_updated=1, category_kept_count=int(by_hand))
        moved = "category: 'Dining' -> 'Coffee Shops (new)'"
        assert any("Blue Bottle Cafe" in change for change in edit["changes"])
        assert (moved in edit["changes"]) is not by_hand
        assert "tags updated" not in edit["changes"]

    @in_turn
    def test_the_same_file_again_adds_nothing(
        self, caller: TestClient, account_id: int
    ) -> None:
        first, second = [
            ok(upload(caller, QFX, account_id=account_id)) for _ in range(2)
        ]

        shows(first, rows_total=6, rows_inserted=6)
        shows(second, rows_total=6, rows_inserted=0, rows_duplicate=6)
        batches = ok(caller.get(f"{FINANCE}/import/batches"))
        assert first["batch_id"] in [batch["id"] for batch in batches]
        batch = ok(caller.get(f"{FINANCE}/import/batches/{first['batch_id']}"))
        shows(batch, rows_total=6, rows_inserted=6)
        assert [row["parsed_status"] for row in batch["rows"]] == ["inserted"] * 6

    @pytest.mark.parametrize(
        ("name", "data", "asked", "status"),
        [
            pytest.param("statement.pdf", b"%PDF-1.4", {}, 415, id="a kind not read"),
            pytest.param("big.csv", b"x" * (10 * 1024**2 + 1), {}, 413, id="too big"),
            pytest.param(QIF, None, {"account_id": 999_999}, 404, id="no such account"),
        ],
    )
    def test_a_file_it_cannot_take_is_refused(
        self,
        caller: TestClient,
        account_id: int,
        name: str,
        data: bytes | None,
        asked: Body,
        status: int,
    ) -> None:
        answer = upload(caller, name, data=data, **{"account_id": account_id} | asked)

        assert answer.status_code == status

    @pytest.mark.usefixtures("_jobs_here")
    def test_one_in_the_background_is_a_job_that_says_how_it_went(
        self, caller: TestClient, account_id: int
    ) -> None:
        started = ok(upload(caller, QIF, account_id=account_id, background=True), 202)
        done = wait_for_job(caller, started["job_id"])

        # The stream closes itself, on how the job ended.
        at = f"/api/v1/jobs/{started['job_id']}/events"
        with caller.stream("GET", at) as stream:
            assert stream.status_code == 200
            told = [
                json.loads(line.removeprefix("data:"))
                for line in stream.iter_lines()
                if line.startswith("data:")
            ]

        for end in (done, told[-1]):
            assert (end["status"], end["result"]["rows_inserted"]) == ("done", 8)
        assert ok(caller.get(f"{FINANCE}/transactions"))["total"] == 8

    @pytest.mark.usefixtures("_jobs_here")
    def test_one_that_fails_in_the_background_says_why(
        self, caller: TestClient
    ) -> None:
        """Of no account, which a QIF does not say, and only the job finds."""
        started = ok(upload(caller, QIF, background=True), 202)

        failed = wait_for_job(caller, started["job_id"])

        assert failed["status"] == "failed"
        assert "account_id" in failed["error"]

    def test_a_job_there_is_none_of_is_not_found(self, caller: TestClient) -> None:
        asked = [caller.get(f"/api/v1/jobs/nope{end}") for end in ("", "/events")]

        assert [answer.status_code for answer in asked] == [404, 404]

    async def test_an_account_deleted_is_not_offered_again(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        """Its rows are counted and left out, not skipped and not landed."""
        amex = await ledger.account(
            "AMEX CARD", account_type="credit_card", classification="liability"
        )
        await ledger.svc.soft_delete_account(amex.id, owner_user_id=ledger.owner)
        for currency in DEFAULT_CURRENCIES:
            await ledger.svc.get_or_create_currency(currency["code"])
        for profile in CSV_IMPORT_PROFILES:
            ledger.db.add(FinanceImportProfile(is_system=True, **profile))

        shown = ok(upload(caller, "sample_quicken_all.csv", "import/preview"))

        shows(shown, rows_ignored=3, rows_skipped=0, rows_inserted=2)
        shows(shown, removed_accounts=["AMEX CARD"], new_accounts=["CHECKING"])
        assert "AMEX CARD" not in shown["inserts_by_account"]


class TestInvestmentImports:
    at = "import-investments"

    def test_a_preview_replays_the_positions_and_writes_nothing(
        self, caller: TestClient
    ) -> None:
        shown = ok(upload(caller, LEDGER, f"{self.at}/preview"))

        shows(shown, activities_parsed=7)
        shows(shown, first_date="2022-02-17", last_date="2024-12-13")
        held = {p["name"]: (p["shares"], p["value"]) for p in shown["positions"]}
        # Each at its last price in the file: 55.85 shares at $38.00.
        assert held["Schwab Small Cap Index"] == (55.85, 212_230)
        # Exchanged away, and still said: this is the replay.
        assert held["Vanguard Total Int Stk Idx Adm"] == (0.0, 0)
        assert held["Vanguard Total Intl Stk Idx I"] == (14.0, 161_000)
        assert shown["total_value"] == 212_230 + 161_000
        assert ok(caller.get(ACCOUNTS))["total"] == 0

    def test_a_kind_of_activity_it_does_not_know_is_refused(
        self, caller: TestClient
    ) -> None:
        data = (
            b"Settled Transactions 01/01/2020 to 08/10/2026\n"
            b"Transaction Date\tDescription\tType\tUnits\tPrice\tTotal Amount\n"
            b"01/01/2024\tSome Fund\tMYSTERY MEAT\t1\t$1.00\t$1.00\n"
        )

        answer = upload(caller, "bogus.tsv", f"{self.at}/preview", data)

        assert answer.status_code == 422

    async def test_it_lands_in_an_account_there_is(
        self, caller: TestClient, ledger: Ledger
    ) -> None:
        account = await ledger.account("HSA", account_type="brokerage")

        done = ok(upload(caller, LEDGER, self.at, account_id=account.id))

        shows(done, activities_parsed=7, trades_inserted=7, securities_created=3)
        shows(done, account_id=account.id, account_created=False)
        held = ok(caller.get(f"{ACCOUNTS}/{account.id}/holdings"))["items"]
        assert held
        assert "Vanguard Total Int Stk Idx Adm" not in {h["ticker"] for h in held}

    def test_or_in_one_it_makes_by_name(self, caller: TestClient) -> None:
        done = ok(upload(caller, LEDGER, self.at, account_name="HSA"))

        shows(done, account_created=True, account_name="HSA", trades_inserted=7)
        [account] = ok(caller.get(ACCOUNTS))["items"]
        shows(account, id=done["account_id"], account_type="brokerage")
        shows(account, classification="asset")

    @pytest.mark.parametrize(
        ("asked", "status"),
        [
            ({}, 400),
            ({"account_id": 999_999}, 404),
            ({"account_name": "HSA", "profile": "schwab"}, 400),
        ],
    )
    def test_with_nowhere_to_land_or_no_way_to_read_it_it_is_refused(
        self, caller: TestClient, asked: Body, status: int
    ) -> None:
        assert upload(caller, LEDGER, self.at, **asked).status_code == status


class TestChanges:
    """An assistant's proposals, over the routes the person answers on."""

    @pytest.fixture
    async def txns(self, ledger: Ledger) -> list[FinanceTransaction]:
        account = await ledger.account()
        return [await ledger.txn(account, -897 - n, f"Deli {n}") for n in range(3)]

    @pytest.fixture
    async def groceries(self, ledger: Ledger) -> Any:
        return await ledger.category("Food & Dining:Groceries")

    @pytest.fixture
    def payloads(self, groceries: Any, txns: list[FinanceTransaction]) -> list[Body]:
        """What files each of ``txns`` under one category."""
        return [{"transaction_id": t.id, "category_id": groceries.id} for t in txns]

    def _propose(
        self,
        caller: TestClient,
        payload: Body,
        change_type: str = "transaction.categorize",
    ) -> Body:
        sent = {"change_type": change_type, "payload": payload}
        return ok(caller.post(CHANGES, json=sent))

    async def test_one_waits_says_what_it_is_and_is_done_when_approved(
        self,
        caller: TestClient,
        ledger: Ledger,
        txns: list[FinanceTransaction],
        payloads: list[Body],
    ) -> None:
        change = self._propose(caller, payloads[0])
        waiting = ok(caller.get(CHANGES))["items"]

        approved = ok(caller.post(f"{CHANGES}/{change['id']}/approve"))

        shows(change, status="pending", title="Categorize a transaction")
        assert any("Deli 0" in row["value"] for row in change["display"])
        assert [c["id"] for c in waiting] == [change["id"]]
        assert approved["status"] == "approved"
        await ledger.db.refresh(txns[0])
        assert txns[0].category_id == payloads[0]["category_id"]

    async def test_one_rejected_is_kept_and_not_done(
        self,
        caller: TestClient,
        ledger: Ledger,
        txns: list[FinanceTransaction],
        payloads: list[Body],
    ) -> None:
        change = self._propose(caller, payloads[0])

        rejected = ok(caller.post(f"{CHANGES}/{change['id']}/reject"))
        waiting = ok(caller.get(CHANGES))["items"]
        trail = ok(caller.get(CHANGES, params={"status": "rejected"}))["items"]
        after = caller.post(f"{CHANGES}/{change['id']}/approve")

        assert (rejected["status"], waiting) == ("rejected", [])
        assert [c["id"] for c in trail] == [change["id"]]
        assert after.status_code == 400
        await ledger.db.refresh(txns[0])
        assert txns[0].category_id is None

    async def test_one_taken_back_says_why(
        self, caller: TestClient, ledger: Ledger, payloads: list[Body]
    ) -> None:
        """Or the card shows it as the person's own no."""
        agent = "finance-assistant"
        [row] = await change_queue.propose_many(
            ledger.db,
            "transaction.categorize",
            payloads[:1],
            owner_user_id=ledger.owner,
            proposed_by_agent=agent,
        )
        await change_queue.withdraw(
            ledger.db,
            row.id,
            agent_slug=agent,
            owner_user_id=ledger.owner,
            reason="Superseded.",
        )

        [item] = ok(caller.get(f"{CHANGES}/batch/{row.batch_id}"))["items"]

        shows(item, status="rejected")
        shows(item, note="Withdrawn by finance-assistant. Superseded.")

    async def test_a_batch_is_approved_but_for_those_left_out(
        self,
        caller: TestClient,
        ledger: Ledger,
        payloads: list[Body],
    ) -> None:
        rows = await change_queue.propose_many(
            ledger.db, "transaction.categorize", payloads, owner_user_id=ledger.owner
        )
        waiting = ok(caller.get(CHANGES))["items"]

        done = ok(
            caller.post(
                f"{CHANGES}/batch/{rows[0].batch_id}/approve",
                json={"exclude_ids": [rows[1].id]},
            )
        )

        assert {c["batch_id"] for c in waiting} == {rows[0].batch_id}
        shows(done, approved=2, rejected=1)
        filed = payloads[0]["category_id"]
        assert [
            row.category_id for row in await rows_of(ledger.db, FinanceTransaction)
        ] == [filed, None, filed]

    def test_one_that_breaks_keeps_why_and_tells_the_caller_nothing(
        self, caller: TestClient
    ) -> None:
        async def breaks(*_: Any) -> None:
            raise RuntimeError("secret internal detail")

        with note_type("test.breaks", execute=breaks):
            change = self._propose(caller, {"text": "hi"}, "test.breaks")
            broke = caller.post(f"{CHANGES}/{change['id']}/approve")
            kept = ok(caller.get(f"{CHANGES}/{change['id']}"))

        assert broke.status_code == 500
        assert "secret internal detail" not in broke.text
        assert kept["status"] == "pending"
        assert "secret internal detail" in kept["error"]
