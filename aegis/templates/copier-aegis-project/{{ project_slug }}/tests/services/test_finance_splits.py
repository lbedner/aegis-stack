"""Split transactions: one purchase, many categories.

The schema (``FinanceTransactionSplit`` + ``is_split``) predates this;
these tests pin the surface that makes it a feature. The contract:

- The parent row is never touched - its amount, category and history
  stay exactly as imported. Splits are separate child rows.
- Parts are given as positive magnitudes and the service fills the
  difference: split a $76 Target run knowing only "food was $25" and a
  $51 remainder line inheriting the parent's own category appears.
- Category reporting swaps a split parent for its lines - budgets and
  the categories tab count $25 of food, not $76 of Shopping - while
  payee, cashflow and account math stay on the parent (the lines sum to
  it, so nothing double-counts).
"""

from datetime import date
from typing import Any, NamedTuple

import pytest

from app.services import change_queue
from app.services.finance.domains.ledger import queries as ledger_queries
from app.services.finance.domains.planning import queries as planning_queries
from app.services.finance.domains.planning.budgets import (
    queries as budget_queries,
)
from app.services.finance.schemas import SplitPart
from app.services.finance.service import FinanceService
from tests._session import in_turn
from tests.services._finance_factories import seed_account, seed_txn

AUG = date(2026, 8, 15)


class Run(NamedTuple):
    txn_id: int
    shopping_id: int
    food_id: int


async def _run(svc: FinanceService, amount: int = -7_600) -> Run:
    shopping = await svc.get_or_create_category_from_hint("Shopping")
    food = await svc.get_or_create_category_from_hint("Food:Groceries")
    account = await seed_account(svc)
    txn = await seed_txn(
        svc, account.id, amount, AUG, name="Target", category_id=shopping.id
    )
    return Run(txn.id, shopping.id, food.id)


@pytest.fixture
async def run(svc: FinanceService) -> Run:
    """A $76 Target run, filed under Shopping."""
    return await _run(svc)


async def _split(svc: FinanceService, run: Run, *amounts: int) -> list[Any]:
    """The run with a line of food for each of ``amounts``."""
    parts = [SplitPart(amount=cents, category_id=run.food_id) for cents in amounts]
    return await svc.split_transaction(run.txn_id, parts, owner_user_id=1)


class TestSplitTransaction:
    @pytest.mark.parametrize(
        ("total", "parts", "lines"),
        [
            # The $51 difference, filed under the parent's own category.
            (-7_600, [2_500], [(-2_500, "food"), (-5_100, "shopping")]),
            (-7_600, [7_599], [(-7_599, "food"), (-1, "shopping")]),
            # Exact parts add no remainder line.
            (-7_600, [2_500, 5_100], [(-2_500, "food"), (-5_100, "food")]),
            # Magnitudes follow the parent's sign: a refund, a paycheck.
            (7_600, [2_500], [(2_500, "food"), (5_100, "shopping")]),
        ],
    )
    async def test_the_lines_are_the_parts_and_the_rest(
        self,
        total: int,
        parts: list[int],
        lines: list[tuple[int, str]],
        svc: FinanceService,
    ) -> None:
        run = await _run(svc, total)

        splits = await _split(svc, run, *parts)

        filed = {"food": run.food_id, "shopping": run.shopping_id}
        assert [(s.amount, s.category_id) for s in splits] == [
            (amount, filed[category]) for amount, category in lines
        ]
        parent = await ledger_queries.transaction_by_id(svc.db, run.txn_id)
        assert parent is not None
        assert (parent.amount, parent.category_id) == (total, run.shopping_id)
        assert parent.is_split is True

    @in_turn
    async def test_resplitting_replaces_the_prior_lines_and_unsplitting_them_all(
        self, svc: FinanceService, run: Run
    ) -> None:
        """Correcting a split must not stack new lines on the old ones."""
        for part, rest in ((2_500, 5_100), (3_000, 4_600)):
            await _split(svc, run, part)

            by_parent = await svc.transaction_splits([run.txn_id])
            assert [s.amount for s in by_parent[run.txn_id]] == [-part, -rest]

        assert await svc.unsplit_transaction(run.txn_id, owner_user_id=1) == 2

        parent = await ledger_queries.transaction_by_id(svc.db, run.txn_id)
        assert parent is not None
        assert parent.is_split is False
        assert await svc.transaction_splits([run.txn_id]) == {}

    @pytest.mark.parametrize(
        ("parts", "why"),
        [
            ([9_999], "exceed"),
            ([-2_500], "positive"),
            ([0], "positive"),
            ([], "at least one"),
        ],
    )
    async def test_parts_that_cannot_be_are_rejected(
        self, parts: list[int], why: str, svc: FinanceService, run: Run
    ) -> None:
        """Parts are magnitudes; the parent's sign is applied for you."""
        with pytest.raises(ValueError, match=why):
            await _split(svc, run, *parts)


class TestSplitAwareReporting:
    @pytest.fixture
    async def split(self, svc: FinanceService, run: Run) -> Run:
        await _split(svc, run, 2_500)
        return run

    async def test_spend_by_category_counts_lines_not_the_parent(
        self, svc: FinanceService, split: Run
    ) -> None:
        """The budget-actuals read: $25 of food and $51 of shopping,
        never $76 of shopping (and never both, which would double-count)."""
        spent = await planning_queries.spend_by_category(
            svc.db,
            owner_user_id=1,
            start=date(2026, 8, 1),
            end=date(2026, 9, 1),
            category_ids=[split.shopping_id, split.food_id],
        )

        assert spent == {split.food_id: 2_500, split.shopping_id: 5_100}

    async def test_outflow_tuples_swaps_the_parent_for_its_lines(
        self, svc: FinanceService, split: Run
    ) -> None:
        """The budget-summary corpus: category tallies see the lines,
        while the payee tally still sees the full $76 under Target."""
        rows = await budget_queries.outflow_tuples(
            svc.db, owner_user_id=1, start=date(2026, 8, 1), end=date(2026, 9, 1)
        )

        amounts_by_category: dict[int | None, int] = {}
        for category_id, _merchant, _original, _name, amount, _stream in rows:
            amounts_by_category[category_id] = (
                amounts_by_category.get(category_id, 0) + amount
            )
        assert amounts_by_category == {split.food_id: -2_500, split.shopping_id: -5_100}
        assert all(name == "Target" for _c, _m, _o, name, _a, _s in rows)
        assert sum(amount for *_ignored, amount, _stream in rows) == -7_600

    async def test_category_usage_rows_count_the_lines(
        self, svc: FinanceService, split: Run
    ) -> None:
        """The categories tab: food shows 1 use / $25, shopping shows the
        $51 remainder rather than the whole run."""
        rows = await ledger_queries.category_usage_rows(svc.db, owner_user_id=1)

        by_id = {row[0]: (row[4], row[5]) for row in rows}
        assert by_id[split.food_id] == (1, -2_500)
        assert by_id[split.shopping_id] == (1, -5_100)

    async def test_category_spend_totals_count_the_lines(
        self, svc: FinanceService, split: Run
    ) -> None:
        totals = dict(
            await ledger_queries.category_spend_totals(
                svc.db, owner_user_id=1, start=date(2026, 8, 1)
            )
        )

        assert totals["Food:Groceries"] == -2_500
        assert totals["Shopping"] == -5_100

    async def test_register_category_filter_surfaces_the_split_parent(
        self, svc: FinanceService, split: Run
    ) -> None:
        """Filtering the register by a line's category must find the
        parent - the $76 Target row IS where the $25 of food lives."""
        account = await seed_account(svc, "Other")
        whole, _gas = [
            await seed_txn(svc, account.id, -4_000, AUG, category_id=category)
            for category in (split.food_id, split.shopping_id)
        ]

        rows, total = await ledger_queries.transactions_page(
            svc.db, owner_user_id=1, category_id=split.food_id
        )

        assert total == 2
        assert {t.id for t in rows} == {split.txn_id, whole.id}

    async def test_split_parents_never_count_as_uncategorized(
        self, svc: FinanceService, run: Run
    ) -> None:
        """An uncategorized parent whose lines are all filed is done -
        it must not sit in the attention queue forever."""
        parent = await ledger_queries.transaction_by_id(svc.db, run.txn_id)
        assert parent is not None
        parent.category_id = None
        await _split(svc, run, 7_600)

        waiting = await ledger_queries.uncategorized_page(svc.db, owner_user_id=1)

        assert waiting == ([], 0)


async def _propose(svc: FinanceService, run: Run, *amounts: int, **part: Any) -> Any:
    parts = [{"amount": a, "category_id": run.food_id, **part} for a in amounts]
    return await change_queue.propose(
        svc.db,
        "transaction.split",
        {"transaction_id": run.txn_id, "parts": parts},
        owner_user_id=1,
        proposed_by_agent="finance-assistant",
    )


class TestSplitChangeType:
    """The agent write surface: ``transaction.split`` rides the
    propose/approve queue like every other mutation - proposed with
    magnitudes, described with the remainder the approval will create,
    executed only on the user's nod."""

    @pytest.mark.parametrize("filed", [True, False])
    async def test_a_card_names_the_rest_only_when_there_is_some(
        self, filed: bool, svc: FinanceService, run: Run
    ) -> None:
        parent = await ledger_queries.transaction_by_id(svc.db, run.txn_id)
        assert parent is not None
        parent.category_id = run.shopping_id if filed else None
        whole, part = [await _propose(svc, run, a) for a in (7_600, 7_599)]

        cards = [await change_queue.describe_change(svc.db, c) for c in (whole, part)]

        rest = ("Shopping" if filed else "Uncategorized", "$0.01 · the rest")
        assert [[(row.label, row.value) for row in card[2:]] for card in cards] == [
            [],
            [rest],
        ]

    async def test_propose_describes_and_approve_executes(
        self, svc: FinanceService, run: Run
    ) -> None:
        row = await _propose(svc, run, 2_500, memo="groceries")
        card = await change_queue.describe_change(svc.db, row)

        # Itemized: one row per line, so the approval card reads as the
        # split the user is about to authorize - remainder included.
        assert [(line.label, line.value) for line in card[1:]] == [
            ("Food:Groceries", "$25.00 · groceries"),
            ("Shopping", "$51.00 · the rest"),
        ]
        # The subject line reads like a person wrote it, not a log line.
        assert "Aug 15, 2026" in card[0].value
        assert "2026-08-15" not in card[0].value

        await change_queue.approve(svc.db, row.id, owner_user_id=1)

        by_parent = await svc.transaction_splits([run.txn_id])
        assert [s.amount for s in by_parent[run.txn_id]] == [-2_500, -5_100]

    @pytest.mark.parametrize(
        ("parts", "why"),
        [
            ([-2_500], "positive magnitudes"),
            ([0], "positive magnitudes"),
            ([], "at least one part"),
        ],
    )
    async def test_bad_magnitudes_die_at_propose_not_as_cards(
        self, parts: list[int], why: str, svc: FinanceService, run: Run
    ) -> None:
        """The queue's contract: a card the user cannot safely approve
        must never exist. Negative or empty parts are refused at the
        door, so the error loops back to the agent instead of lingering
        as a zombie card."""
        with pytest.raises(ValueError, match=why):
            await _propose(svc, run, *parts)

    async def test_an_overflowing_proposal_fails_at_approve_and_stays_pending(
        self, svc: FinanceService, run: Run
    ) -> None:
        """Magnitude rules are the service's; the queue's job is to
        surface the failure as audit and leave the decision open."""
        row = await _propose(svc, run, 9_999_999)

        with pytest.raises(ValueError, match="exceed"):
            await change_queue.approve(svc.db, row.id, owner_user_id=1)

        assert row.status == "pending"
        assert "exceed" in (row.result or {}).get("error", "")
