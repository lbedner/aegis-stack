"""The propose/approve queue: AI writes land as pending changes.

Confirmation is structural, not prompt discipline: the sandbox's only write
tool is ``propose``, execution happens exclusively through ``approve``, and
the model cannot skip the confirmation because no direct-write tool exists.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import date, timedelta
from typing import Any

import pytest
from queryspy import record
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import db as app_db
from app.services import change_queue
from app.services.change_queue import PendingChange
from app.services.finance.domains.ledger.transactions import transaction_tags
from app.services.finance.models import (
    FinanceCategory,
    FinanceRecurringStream,
    FinanceTransaction,
)
from app.services.finance.service import FinanceService
from tests.services._finance_factories import (
    seed_account,
    seed_category,
    seed_stream,
    seed_txn,
)

CATEGORIZE = "transaction.categorize"
PAYEE = "transaction.assign_payee"
TAG = "transaction.tag"
UNTAG = "transaction.untag"
MATCH = "recurring.match"

AGENT = "finance-assistant"
GROCERIES = "Food & Dining:Groceries"
GROUNDED = "Hudson Valley Grounded"


@pytest.fixture
async def txns(svc: FinanceService) -> list[FinanceTransaction]:
    account = await seed_account(svc)
    return [
        await seed_txn(
            svc,
            account.id,
            -1_000 - n,
            date(2026, 7, 31) + timedelta(days=n),
            name=f"ATM 88{n}",
        )
        for n in range(3)
    ]


@pytest.fixture
def txn(txns: list[FinanceTransaction]) -> FinanceTransaction:
    return txns[0]


@pytest.fixture
async def categories(async_db_session: AsyncSession) -> dict[str, int]:
    return {
        name: (await seed_category(async_db_session, name)).id or 0
        for name in ("Shopping", GROCERIES)
    }


@pytest.fixture
async def bill(svc: FinanceService) -> FinanceRecurringStream:
    return await seed_stream(
        svc,
        name="Eleanor Nursing Care",
        expected_amount=1_000,
        next_expected_date=date(2026, 7, 31),
    )


Propose = Callable[..., Awaitable[PendingChange]]


@pytest.fixture
def propose(
    svc: FinanceService,
    txn: FinanceTransaction,
    categories: dict[str, int],
    bill: FinanceRecurringStream,
) -> Propose:
    """A change of ``change_type`` to ``txn``: the category, payee or tag
    named ``to``, or the bill it paid."""

    async def _propose(
        change_type: str = CATEGORIZE, to: str = GROCERIES, agent: str | None = None
    ) -> PendingChange:
        said: dict[str, Any] = {
            CATEGORIZE: {"category_id": categories.get(to)},
            PAYEE: {"payee": to},
            MATCH: {"stream_id": bill.id},
        }.get(change_type, {"tag": to})
        return await change_queue.propose(
            svc.db,
            change_type,
            {"transaction_id": txn.id} | said,
            owner_user_id=1,
            proposed_by_agent=agent,
        )

    return _propose


async def _approve(svc: FinanceService, row: PendingChange) -> PendingChange:
    return await change_queue.approve(svc.db, row.id, owner_user_id=1)


async def _reject(svc: FinanceService, row: PendingChange) -> PendingChange:
    return await change_queue.reject(svc.db, row.id, owner_user_id=1)


async def _card(svc: FinanceService, row: PendingChange) -> dict[str, str]:
    return {d.label: d.value for d in await change_queue.describe_change(svc.db, row)}


async def _filed(
    svc: FinanceService, txns: list[FinanceTransaction]
) -> list[int | None]:
    """Where each is filed now, by the table."""
    ids = [txn.id for txn in txns]
    read = select(FinanceTransaction.id, FinanceTransaction.category_id)
    now = dict(
        (await svc.db.exec(read.where(col(FinanceTransaction.id).in_(ids)))).all()
    )
    return [now[n] for n in ids]


async def test_an_unknown_status_is_refused_by_the_table(
    async_db_session: AsyncSession,
) -> None:
    """A typo'd status would silently fall out of every pending/resolved
    read, and they are the audit trail."""
    row = PendingChange(
        owner_user_id=1, change_type=CATEGORIZE, payload={}, status="maybe"
    )
    async_db_session.add(row)

    with pytest.raises(IntegrityError):
        await async_db_session.flush()


# What each type writes on the transaction once it is approved.
@pytest.mark.parametrize(
    ("change_type", "wrote"),
    [
        (CATEGORIZE, "category_id"),
        (PAYEE, "merchant_id"),
        (MATCH, "recurring_stream_id"),
    ],
)
class TestNothingMovesUntilApproved:
    async def test_approved_it_is_done(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        change_type: str,
        wrote: str,
    ) -> None:
        row = await propose(change_type)
        waiting = (row.status, row.resolved_at)
        await svc.db.refresh(txn)
        before = getattr(txn, wrote)

        done = await _approve(svc, row)

        await svc.db.refresh(txn)
        assert (waiting, before) == (("pending", None), None)
        assert getattr(txn, wrote) is not None
        assert (done.status, done.resolved_at is not None) == ("approved", True)

    async def test_rejected_it_never_is_and_that_is_final(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        change_type: str,
        wrote: str,
    ) -> None:
        row = await _reject(svc, await propose(change_type))

        with pytest.raises(ValueError, match="already rejected"):
            await _approve(svc, row)

        await svc.db.refresh(txn)
        assert getattr(txn, wrote) is None
        assert (row.status, row.resolved_at is not None) == ("rejected", True)

    async def test_what_it_names_gone_it_waits_and_says_why(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        bill: FinanceRecurringStream,
        change_type: str,
        wrote: str,
    ) -> None:
        """The person can then reject it knowing what happened."""
        row = await propose(change_type)
        if change_type == MATCH:
            await svc.delete_recurring(bill.id, owner_user_id=1)
        else:
            await svc.soft_delete_transactions([txn.id], owner_user_id=1)

        with pytest.raises(ValueError, match="not found"):
            await _approve(svc, row)

        await svc.db.refresh(row)
        assert row.status == "pending"
        assert "not found" in row.result["error"]
        await svc.db.refresh(txn)
        assert getattr(txn, wrote) is None


@pytest.mark.parametrize(
    ("change_type", "payload", "why"),
    [
        ("ledger.set_on_fire", {}, "unknown change type"),
        (CATEGORIZE, {}, "category_id"),
        (CATEGORIZE, {"category_id": 2, "amount": -999_999}, "amount"),
        (MATCH, {"stream_id": 1, "force": True}, "force"),
        (PAYEE, {"payee": "   "}, "payee"),
    ],
)
async def test_a_card_that_could_not_be_approved_is_never_made(
    svc: FinanceService, change_type: str, payload: dict[str, Any], why: str
) -> None:
    with pytest.raises(ValueError, match=why):
        await change_queue.propose(
            svc.db, change_type, {"transaction_id": 1} | payload, owner_user_id=1
        )


@pytest.mark.parametrize(
    ("already", "change_type", "to", "label", "shown"),
    [
        (None, CATEGORIZE, GROCERIES, "Category", f"Uncategorized → {GROCERIES}"),
        (
            (CATEGORIZE, "Shopping"),
            CATEGORIZE,
            GROCERIES,
            "Category",
            f"Shopping → {GROCERIES}",
        ),
        (None, PAYEE, GROUNDED, "Payee", f"Unassigned → {GROUNDED}"),
        ((PAYEE, "Chase ATM"), PAYEE, GROUNDED, "Payee", f"Chase ATM → {GROUNDED}"),
        (None, TAG, "Business", "Tags", "none → Business"),
        ((TAG, "Travel"), TAG, "Business", "Tags", "Travel → Business, Travel"),
        # Tags are one by normalized name, so the card says what will happen.
        ((TAG, "Business"), TAG, "business", "Tags", "Business → Business"),
        ((TAG, "Business"), UNTAG, "BUSINESS!", "Tags", "Business → none"),
    ],
)
async def test_a_card_shows_the_move_and_keeps_it_once_approved(
    svc: FinanceService,
    propose: Propose,
    already: tuple[str, str] | None,
    change_type: str,
    to: str,
    label: str,
    shown: str,
) -> None:
    """From what, to what: or approving is a leap of faith, and a card read
    again after it says "Groceries to Groceries"."""
    if already is not None:
        await _approve(svc, await propose(*already))
    row = await propose(change_type, to)

    card = await _card(svc, row)
    await _approve(svc, row)

    assert card[label] == shown
    assert "ATM 880" in card["Transaction"]
    assert await _card(svc, row) == card


async def test_a_rejected_card_keeps_its_moment(
    svc: FinanceService,
    propose: Propose,
    txn: FinanceTransaction,
    categories: dict[str, int],
) -> None:
    """The world moves on, and the card must not follow it."""
    row = await _reject(svc, await propose())

    await svc.categorize_transaction(txn.id, categories["Shopping"], owner_user_id=1)

    assert (await _card(svc, row))["Category"] == f"Uncategorized → {GROCERIES}"


async def test_what_waits_is_listed_and_an_agents_own_when_asked(
    svc: FinanceService, propose: Propose
) -> None:
    """What ``pending()`` reads: before filing a replacement, the agent sees
    what it has open, and nothing anyone else filed."""
    mine, others, nobodys, answered = [
        await propose(agent=agent) for agent in (AGENT, "other-agent", None, AGENT)
    ]
    await _reject(svc, answered)

    everyones = await change_queue.list_changes(svc.db, owner_user_id=1)
    own = await change_queue.list_changes(
        svc.db, owner_user_id=1, proposed_by_agent=AGENT
    )

    assert [row.id for row in everyones] == [nobodys.id, others.id, mine.id]
    assert [row.id for row in own] == [mine.id]


class TestBatches:
    """ "Approve them all" is one decision over many auditable rows: every
    row still resolves individually and keeps its own audit trail."""

    @pytest.fixture
    async def rows(
        self,
        svc: FinanceService,
        txns: list[FinanceTransaction],
        categories: dict[str, int],
    ) -> AsyncIterator[list[PendingChange]]:
        filed = {"category_id": categories[GROCERIES]}
        # Held, so that the session has it to hand for each row.
        _category = await svc.db.get(FinanceCategory, categories[GROCERIES])
        yield await change_queue.propose_many(
            svc.db,
            CATEGORIZE,
            [{"transaction_id": t.id} | filed for t in txns],
            owner_user_id=1,
            proposed_by_agent=AGENT,
        )

    async def test_one_is_of_one_id_and_rejected_moves_nothing(
        self,
        svc: FinanceService,
        txns: list[FinanceTransaction],
        rows: list[PendingChange],
    ) -> None:
        [batch_id] = {row.batch_id for row in rows}
        before = await _filed(svc, txns)

        summary = await change_queue.reject_rows(svc.db, rows)

        assert batch_id is not None
        assert (len(rows), summary.rejected) == (3, 3)
        assert before == await _filed(svc, txns) == [None] * 3

    async def test_approved_all_but_the_vetoed_are_done(
        self,
        svc: FinanceService,
        txns: list[FinanceTransaction],
        categories: dict[str, int],
        rows: list[PendingChange],
    ) -> None:
        summary = await change_queue.approve_rows(
            svc.db, rows, exclude_ids=[rows[1].id]
        )

        assert (summary.approved, summary.rejected) == (2, 1)
        groceries = categories[GROCERIES]
        assert await _filed(svc, txns) == [groceries, None, groceries]
        assert [row.status for row in rows] == ["approved", "rejected", "approved"]

    async def test_a_bad_row_fails_alone(
        self,
        svc: FinanceService,
        txns: list[FinanceTransaction],
        rows: list[PendingChange],
    ) -> None:
        """One vanished target must not hold the others hostage."""
        await svc.soft_delete_transactions([txns[2].id], owner_user_id=1)

        summary = await change_queue.approve_rows(svc.db, rows)

        assert (summary.approved, summary.failed) == (2, 1)
        assert [row.status for row in rows] == ["approved", "approved", "pending"]
        assert rows[2].result["error"]

    @pytest.mark.parametrize(("size", "why"), [(0, "at least one"), (101, "100")])
    async def test_one_of_none_or_too_many_is_refused(
        self, svc: FinanceService, size: int, why: str
    ) -> None:
        payloads = [{"transaction_id": n, "category_id": 1} for n in range(size)]

        with pytest.raises(ValueError, match=why):
            await change_queue.propose_many(
                svc.db, CATEGORIZE, payloads, owner_user_id=1
            )

    async def test_one_is_withdrawn_in_one_call(
        self, svc: FinanceService, rows: list[PendingChange]
    ) -> None:
        """One card, one call, one reason; and a row the user already
        decided is not dragged back into it."""
        await _reject(svc, rows[0])

        withdrawn = await change_queue.withdraw_batch(
            svc.db,
            rows[0].batch_id,
            agent_slug=AGENT,
            owner_user_id=1,
            reason="Superseded by the five-row card.",
        )

        assert withdrawn == 2
        note = "Withdrawn by finance-assistant. Superseded by the five-row card."
        after = await change_queue.batch_rows(svc.db, rows[0].batch_id, owner_user_id=1)
        notes = {row.id: (row.result or {}).get("note") for row in after}
        assert notes == {rows[0].id: None, rows[1].id: note, rows[2].id: note}


class TestMatch:
    """The manual which-payment-paid-this-bill attach, behind the queue: an
    approval and a click in the Bills tab's picker are one code path."""

    async def test_approved_the_bill_is_paid_and_moves_on(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        bill: FinanceRecurringStream,
    ) -> None:
        await _approve(svc, await propose(MATCH))

        await svc.db.refresh(txn)
        await svc.db.refresh(bill)
        assert txn.recurring_stream_id == bill.id
        assert bill.next_expected_date == date(2026, 8, 31)

    async def test_the_card_names_both_sides_and_says_when_one_is_gone(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        bill: FinanceRecurringStream,
    ) -> None:
        """Approving it then would fail: the card says so first."""
        row = await propose(MATCH)

        card = await _card(svc, row)
        await svc.delete_recurring(bill.id, owner_user_id=1)
        await svc.soft_delete_transactions([txn.id], owner_user_id=1)
        after = await _card(svc, row)

        assert "$10.00" in card["Payment"]
        assert "Jul 31, 2026" in card["Payment"]
        assert card["Bill"] == "Unmatched → Eleanor Nursing Care"
        assert after == {
            "Payment": f"transaction {txn.id} (missing)",
            "Bill": f"Unmatched → bill {bill.id} (missing)",
        }

    async def test_the_card_says_which_bill_loses_the_payment(
        self,
        svc: FinanceService,
        propose: Propose,
        txn: FinanceTransaction,
        bill: FinanceRecurringStream,
    ) -> None:
        holder = await seed_stream(
            svc,
            name="Water",
            expected_amount=1_000,
            next_expected_date=date(2026, 8, 1),
        )
        txn.recurring_stream_id = holder.id
        await svc.db.flush()

        card = await _card(svc, await propose(MATCH))

        assert card["Bill"] == "Water → Eleanor Nursing Care"


async def test_a_payee_is_made_once_and_only_when_approved(
    svc: FinanceService, txns: list[FinanceTransaction]
) -> None:
    """Found or created by its normalized name."""
    rows = [
        await change_queue.propose(
            svc.db, PAYEE, {"transaction_id": t.id, "payee": name}, owner_user_id=1
        )
        for t, name in zip(txns, (GROUNDED, GROUNDED.lower()), strict=False)
    ]
    before = await svc.list_merchants(owner_user_id=1)

    for row in rows:
        await _approve(svc, row)

    [payee] = await svc.list_merchants(owner_user_id=1)
    assert (before, payee.name) == ([], GROUNDED)
    for txn in txns[:2]:
        await svc.db.refresh(txn)
        assert txn.merchant_id == payee.id


class TestTags:
    """The label axis: a set, never a slot."""

    async def _on(self, svc: FinanceService, txn: FinanceTransaction) -> list[str]:
        tags = await transaction_tags(svc.db, [txn.id])
        return sorted(tag.name for tag in tags.get(txn.id, []))

    async def test_they_add_up_and_come_off_one_at_a_time(
        self, svc: FinanceService, propose: Propose, txn: FinanceTransaction
    ) -> None:
        seen = []
        for change_type, tag in (
            (TAG, "Business"),
            (TAG, "Travel"),
            (UNTAG, "Business"),
        ):
            row = await propose(change_type, tag)
            seen.append(await self._on(svc, txn))
            await _approve(svc, row)

        assert seen == [[], ["Business"], ["Business", "Travel"]]
        assert await self._on(svc, txn) == ["Travel"]

    async def test_one_there_is_none_of_does_not_come_off(
        self, svc: FinanceService, propose: Propose
    ) -> None:
        row = await propose(UNTAG, "Nonesuch")

        with pytest.raises(ValueError, match="Nonesuch"):
            await _approve(svc, row)

        await svc.db.refresh(row)
        assert row.status == "pending"
        assert row.result["error"]


class TestWithdraw:
    """The cleanup half of propose: an agent retracting its own pending
    mistake. It lands as a rejection with a note, so the audit trail keeps
    the fumble visible and the user never cleans it up by hand."""

    async def _withdraw(
        self, svc: FinanceService, row: PendingChange, by: str | None, **more: Any
    ) -> PendingChange:
        return await change_queue.withdraw(
            svc.db, row.id, agent_slug=by, owner_user_id=1, **more
        )

    @pytest.mark.parametrize(
        ("said", "note"),
        [
            ({}, "Withdrawn by finance-assistant."),
            ({"reason": "Superseded."}, "Withdrawn by finance-assistant. Superseded."),
        ],
    )
    async def test_the_proposer_takes_back_its_card_saying_why(
        self, svc: FinanceService, propose: Propose, said: dict[str, str], note: str
    ) -> None:
        row = await self._withdraw(svc, await propose(agent=AGENT), AGENT, **said)

        assert (row.status, row.result["note"]) == ("rejected", note)

    @pytest.mark.parametrize("by", ["other-agent", None])
    async def test_nobody_else_does(
        self, svc: FinanceService, propose: Propose, by: str | None
    ) -> None:
        row = await propose(agent=AGENT)

        with pytest.raises(ValueError, match="proposing agent"):
            await self._withdraw(svc, row, by)

    async def test_a_resolved_card_cannot_be_withdrawn(
        self, svc: FinanceService, propose: Propose
    ) -> None:
        row = await _reject(svc, await propose(agent=AGENT))

        with pytest.raises(ValueError, match="already rejected"):
            await self._withdraw(svc, row, AGENT)


async def test_sqlite_waits_for_a_busy_writer() -> None:
    """Tool calls commit on their own connection while the chat run holds
    another; SQLite must wait for the lock, not fail on it."""
    # Every project's tests run on SQLite, so the dialect says nothing
    # about the project; the knob is only wired on a SQLite project.
    if getattr(app_db, "SQLITE_BUSY_TIMEOUT_MS", None) is None:
        pytest.skip("busy_timeout is a SQLite knob")
    async with app_db.async_engine.connect() as conn:
        timeout = (await conn.execute(text("PRAGMA busy_timeout"))).scalar()

    assert timeout == 30000


class TestLegacyInvalidPayloads:
    """Rows filed before a payload rule tightened must stay resolvable.

    Validation guards the DOOR (propose); a stored card that no longer
    validates is exactly the thing reject/withdraw exist to clean up,
    so resolution and description fall back to the raw payload instead
    of raising."""

    @pytest.fixture
    async def row(self, svc: FinanceService) -> PendingChange:
        # Filed directly, the way a pre-validator card exists in the DB.
        row = PendingChange(
            owner_user_id=1,
            change_type="transaction.split",
            payload={
                "transaction_id": 999,
                "parts": [{"amount": -399, "category_id": 1, "memo": None}],
            },
            proposed_by_agent=AGENT,
        )
        svc.db.add(row)
        await svc.db.flush()
        return row

    async def test_one_is_described_and_can_still_be_rejected(
        self, svc: FinanceService, row: PendingChange
    ) -> None:
        card = await _card(svc, row)

        rejected = await _reject(svc, row)

        assert rejected.status == "rejected"
        for shown in (card, rejected.result["display"]):
            assert "-399" in str(shown)  # the raw payload as the record

    async def test_one_can_still_be_withdrawn(
        self, svc: FinanceService, row: PendingChange
    ) -> None:
        withdrawn = await change_queue.withdraw(
            svc.db, row.id, agent_slug=AGENT, owner_user_id=1
        )

        assert withdrawn.status == "rejected"


# Renders the queue twice on purpose (one row per type, then all), so each
# type's read repeats by construction rather than by a loop.
async def test_a_full_queue_renders_without_a_query_per_card(
    svc: FinanceService,
    txns: list[FinanceTransaction],
    categories: dict[str, int],
    bill: FinanceRecurringStream,
) -> None:
    """Each change type describes its rows together, never one per card."""
    filed = {"category_id": categories[GROCERIES]}
    payloads: dict[str, dict[str, Any]] = {
        CATEGORIZE: filed,
        PAYEE: {"payee": "Rent Co"},
        MATCH: {"stream_id": bill.id},
        TAG: {"tag": "home"},
        UNTAG: {"tag": "home"},
        "transaction.split": {"parts": [{"amount": 500} | filed]},
    }
    rows = []
    for change_type, extra in payloads.items():
        rows += await change_queue.propose_many(
            svc.db,
            change_type,
            [{"transaction_id": t.id} | extra for t in txns],
            owner_user_id=1,
        )

    with record(capture_stacks=False) as few:
        await change_queue.cards(svc.db, rows[:: len(txns)])
    with record(capture_stacks=False) as many:
        cards = await change_queue.cards(svc.db, rows)

    assert many.query_count == few.query_count
    assert [c.id for c in cards] == [r.id for r in rows]
    assert all(c.display for c in cards)
