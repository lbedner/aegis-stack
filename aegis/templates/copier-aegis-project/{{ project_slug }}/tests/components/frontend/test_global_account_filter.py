"""Every tab answers to the one account filter.

It sits above the tab strip and reads "All accounts", so it looks global.
It was not: only Overview, Uncategorized and No payee ever registered a
listener, and the rest silently ignored it - which is why changing it
appeared to stop working depending on which tab you were on.
"""

import inspect
from typing import Any

import pytest

from app.components.frontend.dashboard.modals import (
    finance_modal,
    finance_payees_tab,
    finance_recurring_tab,
)
from tests.components.frontend._fakes import FakePage

# Every panel that lists money.
PANELS = [
    finance_modal.OverviewTab,
    finance_modal.TransactionsPanel,
    finance_modal.UncategorizedPanel,
    finance_modal.NoPayeePanel,
    finance_recurring_tab.RecurringTab,
    finance_recurring_tab.ProjectionPanel,
    finance_payees_tab.PayeesTab,
]


@pytest.mark.parametrize(
    ("chosen", "account_id", "shown"),
    [
        (None, 1, True),
        (None, None, True),
        ({1, 2}, 1, True),
        ({1, 2}, 3, False),
        (set(), 1, False),
        # A bill typed in by hand belongs to no account, so no choice of
        # accounts hides it: hidden, it was on no tab at all.
        ({1, 2}, None, True),
        (set(), None, True),
    ],
)
def test_the_filter_shows_the_chosen_accounts_and_what_has_none(
    chosen: set[int] | None, account_id: int | None, shown: bool
) -> None:
    accounts = finance_modal.AccountFilter()
    accounts.selected = chosen
    assert accounts.allows(account_id) is shown


class TestEveryPanelListens:
    @pytest.mark.parametrize("panel_class", PANELS)
    def test_each_panel_reads_the_filter_and_hears_it_change(
        self, panel_class: type[Any]
    ) -> None:
        chosen = finance_modal.AccountFilter()
        listeners: list[Any] = []
        panel = panel_class(
            FakePage(),
            account_filter=chosen,
            register_filter_listener=listeners.append,
        )
        assert panel._account_filter is chosen
        assert len(listeners) == 1

    def test_the_dialog_hands_it_to_every_tab(self) -> None:
        """A panel that accepts the filter but is constructed without it
        silently falls back to its own empty one - listening to nothing."""
        source = inspect.getsource(finance_modal.FinanceDetailDialog)
        factories = source[source.index("factories:") :]
        for tab in ("AccountsTab", "RecurringTab", "ProjectionPanel", "SettingsTab"):
            index = factories.index(tab)
            window = factories[index : index + 160]
            assert "self._account_filter" in window, f"{tab} built without the filter"
