"""A register row sorts by what the column shows.

``DataTable`` sorts a control cell by its ``.data`` (see
``data_table.py``'s ``cell_text``), falling back to ``.value`` for
plain text. Payee and Tags both render a ``ft.Row``, which has no
``.value`` of its own - so both columns stop sorting the moment a cell
is built without setting ``.data``.

That failure is silent. Nothing raises, the rows render correctly, and
the only symptom is a header click that does nothing. Two comments in
the old closures said as much; this asserts it instead.
"""

from __future__ import annotations

from typing import Any

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.finance_modal.transactions_panel.rows import (
    RegisterRowBuilder,
)
from app.components.frontend.dashboard.modals.finance_modal.transactions_view import (
    register_columns,
)


class _RecordingPicker:
    """Stands in for a picker button; records what it was opened for."""

    def __init__(self) -> None:
        self.opened_for: list[list[Any]] = []

    def open_for(self, ids: list[Any], event: ft.ControlEvent) -> None:
        self.opened_for.append(ids)


def _builder(*, all_accounts: bool = False) -> RegisterRowBuilder:
    return RegisterRowBuilder(
        all_accounts=all_accounts,
        account_names={7: "Checking"},
        category_picker=_RecordingPicker(),
        merchant_picker=_RecordingPicker(),
        on_tag_tap=lambda tag: None,
        split_category_cell=lambda record: ft.Text("split"),
    )


TXN = {
    "id": 1,
    "date": "2026-09-18",
    "name": "SQ *BLUE BOTTLE 1234",
    "merchant": "Blue Bottle",
    "category": "Coffee",
    "account_id": 7,
    "source": "plaid",
    "amount": -650,
    "tags": [{"name": "work"}, {"name": "travel"}],
}


TRADE = {"trade_date": "2026-09-18", "type": "buy", "amount": 1000}


@pytest.mark.parametrize(
    ("cell", "changed", "sorts_by"),
    [
        ("payee_cell", {}, "Blue Bottle"),
        # What the column shows when there is no payee.
        ("payee_cell", {"merchant": None}, "SQ *BLUE BOTTLE 1234"),
        ("tags_cell", {}, "work, travel"),
        # ``None`` would sort a blank cell against a string and raise.
        ("tags_cell", {"tags": []}, ""),
    ],
)
def test_a_control_cell_sorts_by_what_it_shows(
    cell: str, changed: dict[str, Any], sorts_by: str
) -> None:
    assert getattr(_builder(), cell)({**TXN, **changed}).data == sorts_by


class TestTheAccountColumn:
    def test_it_is_absent_for_a_single_account_register(self) -> None:
        assert _builder().account_cells(TXN) == []

    def test_it_names_the_account_when_showing_all_of_them(self) -> None:
        cells = _builder(all_accounts=True).account_cells(TXN)
        assert [c.value for c in cells] == ["Checking"]

    def test_an_unknown_account_reads_as_no_value(self) -> None:
        cells = _builder(all_accounts=True).account_cells({**TXN, "account_id": 999})
        assert [c.value for c in cells] == ["—"]


class TestTheRowShape:
    @pytest.mark.parametrize("all_accounts", [False, True])
    @pytest.mark.parametrize(
        ("kind", "record"), [("txn", TXN), ("trade", TRADE)], ids=["txn", "trade"]
    )
    def test_each_row_has_a_cell_for_every_column(
        self, kind: str, record: dict[str, Any], all_accounts: bool
    ) -> None:
        """Both kinds share one table: a row short by a cell silently
        shifts every column after it."""
        row = _builder(all_accounts=all_accounts).row(kind, record)
        assert len(row) == len(register_columns(all_accounts))

    def test_a_trade_is_not_categorised(self) -> None:
        """Trades are position moves, not spending - the category cell
        is a dash rather than a picker trigger."""
        assert _builder().row("trade", TRADE)[2].value == "—"
