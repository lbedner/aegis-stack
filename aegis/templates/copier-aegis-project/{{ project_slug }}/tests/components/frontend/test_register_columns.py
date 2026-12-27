"""The register's column set, and its one conditional column.

Account is shown only in All Accounts. The column and the cell that fills
it are gated on the same flag, so this pins the count: a mismatch between
them does not error, it silently shifts every cell one column left, and
the table reads plausibly wrong (a date under Account, a payee under
Category) rather than obviously broken.
"""

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.finance_modal import (
    _amount_cell,
    ledger_amount_color,
    register_columns,
    register_count_label,
    trades_within_page,
    transaction_table,
)
from tests.components.frontend._tree import walk


class TestRegisterColumns:
    def test_all_accounts_gets_an_account_column(self) -> None:
        """Right after Date, matching every other table that shows it
        (No payee, the payee drill-down, the recurring preview)."""
        assert [c.header for c in register_columns(True)] == [
            "Date",
            "Account",
            "Payee",
            "Category",
            "Tags",
            "Source",
            "Amount",
        ]

    def test_a_single_account_does_not(self) -> None:
        headers = [c.header for c in register_columns(False)]
        assert headers == ["Date", "Payee", "Category", "Tags", "Source", "Amount"]

    # Both row shapes filling the conditional cell, and the cell being
    # empty when the column is absent, are asserted on the rows
    # ``RegisterRowBuilder`` actually returns - see
    # ``test_register_rows.py``. They used to be grepped out of
    # ``TransactionsPanel``'s source, which passed for a row shape that
    # never rendered and broke the moment the cells moved to a module of
    # their own. This class keeps the column SET, which is what it is
    # named for; the row it fills is the builder's business.


class TestExcludedRowsRecede:
    """A row flagged out of reports must LOOK inert where the eye scans:
    the amount. No new element (a dot would collide with status-dot
    semantics elsewhere) - the money color is simply taken away, which
    in a monochrome-first system is itself the statement.
    """

    def test_a_normal_inflow_keeps_its_teal(self) -> None:
        cell = _amount_cell(23_171)
        assert cell.color == ledger_amount_color(23_171)

    def test_an_excluded_amount_is_muted_ink(self) -> None:
        for cents in (23_171, -23_171):
            cell = _amount_cell(cents, excluded=True)
            assert cell.color == ft.Colors.ON_SURFACE_VARIANT

    def test_the_table_wires_the_flag_through(self) -> None:
        """An excluded inflow in a real table renders muted while its
        neighbour keeps the money color."""
        table = transaction_table(
            [
                {
                    "date": "2026-07-17",
                    "name": "Adj Redist Bal",
                    "amount": 23_171,
                    "excluded_from_reports": True,
                },
                {
                    "date": "2026-07-17",
                    "name": "Paycheck",
                    "amount": 23_171,
                    "excluded_from_reports": False,
                },
            ]
        )

        amounts = [
            c for c in walk(table) if isinstance(c, ft.Text) and c.value == "$231.71"
        ]
        assert len(amounts) == 2
        colors = {c.color for c in amounts}
        assert ft.Colors.ON_SURFACE_VARIANT in colors
        assert ledger_amount_color(23_171) in colors


class TestTheRegisterAdmitsItsPageEdge:
    """The register caps what one fetch returns, and the subtitle used to
    claim "685 transactions" while the newest 100 rendered - rows past
    the edge read as data loss (confirmed live: a mid-July pair "just
    not there at all"). The COUNT LINE now states the truth, and the
    Load-more affordance rides beside it in chrome that already existed:
    a bottom footer was tried first and permanently cost the table a
    row's height in a modal with none to spare.
    """

    @pytest.mark.parametrize(
        ("shown", "total", "noun", "label"),
        [
            (100, 685, {}, "Showing 100 of 685 transactions"),
            (685, 685, {}, "685 transactions"),
            (None, 685, {}, "685 transactions"),
            (1, 1, {}, "1 transaction"),
            (13, 40, {"noun": "matching"}, "Showing 13 of 40 matching"),
            (40, 40, {"noun": "matching"}, "40 matching"),
        ],
    )
    def test_the_count_says_how_much_of_the_total_is_shown(
        self, shown: int | None, total: int, noun: dict[str, str], label: str
    ) -> None:
        assert register_count_label(shown, total, **noun) == label


class TestTheLanesStayLevel:
    """The register merges two lanes - paginated transactions, unpaginated
    trades - and must never render one deeper than the other reaches.

    All-accounts showed Chase rows down to the transaction page's edge,
    then a tail of nothing but IRA trades below it: it read as "Chase and
    AMEX just stop after a certain date" (confirmed live) when really the
    transaction PAGE had ended while every trade kept rendering past it.
    """

    @pytest.mark.parametrize(
        ("oldest", "complete", "kept"),
        [
            pytest.param("2026-07-27", False, 2, id="down_to_the_edge_date_itself"),
            pytest.param("2026-07-27", True, 3, id="a_complete_page_has_no_edge"),
            # A brokerage-only install: no transactions, so no edge to wait for.
            pytest.param(None, True, 3, id="no_transactions_at_all"),
        ],
    )
    def test_trades_past_the_page_edge_wait_for_load_more(
        self, oldest: str | None, complete: bool, kept: int
    ) -> None:
        trades = [
            {"trade_date": "2026-07-28", "name": "BUY"},
            {"trade_date": "2026-07-27", "name": "SELL"},
            {"trade_date": "2020-01-01", "name": "OLD BUY"},
        ]
        within = trades_within_page(
            trades, oldest_txn_date=oldest, page_complete=complete
        )
        assert within == trades[:kept]
