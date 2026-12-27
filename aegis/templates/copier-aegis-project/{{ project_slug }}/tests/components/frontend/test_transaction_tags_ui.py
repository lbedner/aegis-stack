"""Tags in the register: the user-defined flag, on screen.

Three surfaces, one mechanism. The bulk-selection row applies a tag to
whatever is checked (the picker's create row means the first flag is
typed, not configured); each row wears its tags as chips beside the
payee; clicking a chip filters the register to that tag, and the row's
inline expand is where a tag comes OFF.
"""

from types import SimpleNamespace
from typing import Any

import flet as ft
import pytest

from app.components.frontend.controls.pickers import BulkActionTrigger, TagPickerButton
from app.components.frontend.controls.tag import Tag
from app.components.frontend.dashboard.modals import finance_modal
from app.components.frontend.dashboard.modals.finance_modal import (
    _transaction_expanded_content,
    transaction_tag_chips,
)
from app.components.frontend.dashboard.modals.finance_modal.curation_shared import (
    TagApplyMixin,
)
from app.components.frontend.dashboard.modals.finance_modal.transactions_panel import (
    bulk,
)
from app.components.frontend.state import session_state
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._fakes import FakePage
from tests.components.frontend._tree import texts as _texts
from tests.components.frontend._tree import walk as _walk

FLAGGED = {"id": 7, "name": "Flagged", "color": None}
TAX = {"id": 8, "name": "Tax 2026", "color": "#F5A623"}

# Every panel that edits transactions.
EDITORS = (
    finance_modal.TransactionsPanel,
    finance_modal.UncategorizedPanel,
    finance_modal.NoPayeePanel,
)


class TestRowChips:
    def test_chips_carry_the_names(self) -> None:
        chips = transaction_tag_chips([FLAGGED, TAX])
        rendered = " ".join(t for chip in chips for t in _texts(chip))
        assert "Flagged" in rendered
        assert "Tax 2026" in rendered

    def test_a_tag_color_is_worn_and_the_default_is_accent(self) -> None:
        chips = transaction_tag_chips([FLAGGED, TAX])
        tags = [n for chip in chips for n in _walk(chip) if isinstance(n, Tag)]
        assert tags[0].border.top.color == Theme.Colors.PRIMARY
        assert tags[1].border.top.color == "#F5A623"

    def test_the_cap_folds_the_tail_into_a_count(self) -> None:
        """A register row is one line; three tags cannot widen it."""
        many = [FLAGGED, TAX, {"id": 9, "name": "Trip", "color": None}]
        chips = transaction_tag_chips(many, cap=2)
        rendered = " ".join(t for chip in chips for t in _texts(chip))
        assert "Flagged" in rendered and "Tax 2026" in rendered
        assert "Trip" not in rendered
        assert "+1" in rendered

    def test_no_tags_no_controls(self) -> None:
        assert transaction_tag_chips([]) == []

    def test_compact_chips_are_actually_smaller(self) -> None:
        """The register column is dense; its chips shrink so a name like
        "Marisa" fits inside the pill instead of overflowing it."""

        def _chip_text(chips):
            return next(
                n
                for chip in chips
                for n in _walk(chip)
                if isinstance(getattr(n, "value", None), str) and n.value
            )

        regular = _chip_text(transaction_tag_chips([FLAGGED]))
        compact = _chip_text(transaction_tag_chips([FLAGGED], compact=True))
        assert compact.size < regular.size

    def test_chips_are_clickable_when_a_tap_handler_is_given(self) -> None:
        seen: list[dict] = []
        chips = transaction_tag_chips([FLAGGED], on_tap=seen.append)
        clickable = [
            n for chip in chips for n in _walk(chip) if getattr(n, "on_click", None)
        ]
        assert clickable
        clickable[0].on_click(None)
        assert seen == [FLAGGED]


class TestExpandedDetail:
    TXN = {"id": 3, "name": "Purchase", "amount": -1_000, "tags": [FLAGGED]}

    def test_tags_appear_with_a_remove_affordance(self) -> None:
        removed: list[tuple[dict, dict]] = []
        content = _transaction_expanded_content(
            self.TXN, on_remove_tag=lambda txn, tag: removed.append((txn, tag))
        )
        assert "Flagged" in " ".join(_texts(content))
        closes = [
            n
            for n in _walk(content)
            if getattr(n, "icon", None) == ft.Icons.CLOSE
            and getattr(n, "on_click", None)
        ]
        assert closes
        closes[0].on_click(None)
        assert removed == [(self.TXN, FLAGGED)]

    def test_an_untagged_row_shows_no_tags_block(self) -> None:
        content = _transaction_expanded_content(
            {**self.TXN, "tags": []}, on_remove_tag=lambda txn, tag: None
        )
        assert "Tags" not in " ".join(_texts(content))


class TestPicker:
    def test_the_picker_offers_to_create_what_you_typed(self) -> None:
        picker = TagPickerButton(
            tags=[("Flagged", "Flagged")],
            on_pick=lambda ids, key: None,
            on_create=lambda ids, text: None,
        )
        picker._render_rows("Tax 2026")
        rendered = " ".join(
            t for row in picker._rows_column.controls for t in _texts(row)
        )
        assert 'Create "Tax 2026"' in rendered


class _NullPicker:
    """A picker that records nothing; these tests never open one."""

    def open_for(self, ids: list, event: object) -> None:
        return None


class TestRegisterWiring:
    """The panel actually uses the pieces: a Tags COLUMN of compact chips
    (not squatting in the payee cell), a Tag bulk action, and a
    tag_id-filtered fetch."""

    @pytest.mark.parametrize("panel_class", EDITORS)
    def test_every_editor_offers_its_verbs_on_a_selection(
        self, panel_class: type[Any]
    ) -> None:
        """The register is not special: the two Review work queues edit
        transactions too, so Tag rides their selection rows as well, and one
        mixin owns applying it. A trigger is INVISIBLE until its
        ``set_count()`` is called: one added to the row but skipped in the
        selection handler never appears (confirmed live: Tag and Delete were
        in the layout and never on screen)."""
        panel = panel_class(FakePage())
        panel._selected = panel._selected_txn_ids = {1, 2}
        panel._mode = "rows"
        panel._update_selection_label()

        triggers = [n for n in _walk(panel) if isinstance(n, BulkActionTrigger)]
        assert panel._bulk_tag_trigger in triggers
        assert panel._tag_picker in _walk(panel)
        assert [t.tooltip for t in triggers if not t.visible] == []
        assert "_apply_tag" not in vars(panel_class)
        assert panel_class._apply_tag is TagApplyMixin._apply_tag

    def test_the_register_offers_delete_behind_a_confirmation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Delete rides the selection row like the other bulk verbs, but
        being the one irreversible-feeling verb it asks first (destructive
        red confirm), restating the count and dollar sum the selection label
        already shows."""
        asked: list[dict[str, Any]] = []
        monkeypatch.setattr(
            bulk,
            "ConfirmDialog",
            lambda _page, **dialog: SimpleNamespace(show=lambda: asked.append(dialog)),
        )
        panel = finance_modal.TransactionsPanel(FakePage())
        panel.page = page = FakePage()
        panel._selected_txn_ids, panel._selected_amount = {1, 2}, -5_000

        panel._bulk_delete_trigger.on_tap_down(None)

        ((dialog,), deleting) = asked, page.tasks
        assert dialog["title"] == "Delete 2 transactions?"
        assert "$50.00" in dialog["message"]
        assert dialog["destructive"] is True
        assert deleting == []

    def test_the_tags_cell_rides_its_own_column(self) -> None:
        """Both row shapes fill the Tags cell - a trade row skipping it
        would shift every later cell one column left, the same silent
        misalignment the Account column's tests pin.

        Asserted on the rows the builder returns. The previous version
        counted ``_tags_cell(record)`` twice in the panel's source,
        which passed for a row shape that never rendered and broke the
        moment the cells moved to a module of their own.
        """
        from app.components.frontend.dashboard.modals.finance_modal.transactions_panel.rows import (  # noqa: E501
            RegisterRowBuilder,
        )

        builder = RegisterRowBuilder(
            all_accounts=False,
            account_names={},
            category_picker=_NullPicker(),
            merchant_picker=_NullPicker(),
            on_tag_tap=lambda tag: None,
            split_category_cell=lambda record: ft.Text("split"),
        )
        txn = {
            "id": 1,
            "date": "2026-09-18",
            "name": "SQ *COFFEE",
            "merchant": "Blue Bottle",
            "amount": -650,
            "tags": [{"name": "work"}],
        }
        trade = {"trade_date": "2026-09-18", "type": "buy", "amount": 1000}
        assert len(builder.row("txn", txn)) == len(builder.row("trade", trade))

        # The chips ride the Tags cell, not the payee cell.
        assert "work" in _texts(builder.tags_cell(txn))
        assert "work" not in _texts(builder.payee_cell(txn))

    async def test_a_tapped_chip_narrows_what_is_fetched(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        asked: dict[str, Any] = {}

        async def get(path: str, params: Any = None, **_: Any) -> dict[str, Any]:
            asked[path] = params
            return {}

        api = SimpleNamespace(get=get)
        monkeypatch.setattr(
            session_state,
            "get_session_state",
            lambda _: SimpleNamespace(api_client=api),
        )
        panel = finance_modal.TransactionsPanel(FakePage())
        panel.page = FakePage()

        panel._filter_by_tag(TAX)
        await panel._load()

        assert asked["/api/v1/finance/transactions"]["tag_id"] == TAX["id"]
