"""Tests for the shared table controls' column sizing contract.

Both table families (plain and expandable) size their cells from the same
``DataTableColumn``, so they are held to the same contract here. They drifted
once: a flex-weight experiment landed in one and not the other, and every
width-less column in an expandable table collapsed to a few pixels, wrapping
its text one character per line.
"""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import flet as ft
import pytest

from app.components.frontend.controls.data_table import (
    DataTable,
    DataTableColumn,
    DataTableHeader,
    DataTableRow,
    style_cell,
)
from app.components.frontend.controls.expandable_data_table import (
    EXPAND_ICON_WIDTH,
    ExpandableRow,
    ExpandableTableHeader,
    ExpandableTableRow,
)

COLUMNS = [
    DataTableColumn("Ticker", width=90),
    DataTableColumn("Name"),
    DataTableColumn("Market Value", width=150, alignment="right"),
]
VALUES = ["6643", "FID FRDM 2040", "$1.00"]


def _cells(container: ft.Container) -> list[ft.Container]:
    row = container.content
    assert isinstance(row, ft.Row)
    return list(row.controls)


def _expandable_row(cells: list[Any]) -> ft.Container:
    """The visible line of an expandable row, over its folded detail."""
    row = ExpandableTableRow(
        COLUMNS,
        ExpandableRow(cells=cells, expanded_content=ft.Text("detail")),
        is_expanded=False,
        on_toggle=lambda _e: None,
    )
    return row.content.controls[0].content


@pytest.mark.parametrize(
    ("line", "gutters"),
    [
        pytest.param(lambda: DataTableHeader(COLUMNS), [], id="header"),
        pytest.param(lambda: DataTableRow(COLUMNS, VALUES), [], id="row"),
        # An expandable table's cells follow the arrow's gutter.
        pytest.param(
            lambda: ExpandableTableHeader(COLUMNS),
            [EXPAND_ICON_WIDTH],
            id="expandable_header",
        ),
        pytest.param(
            lambda: _expandable_row(VALUES), [EXPAND_ICON_WIDTH], id="expandable_row"
        ),
    ],
)
def test_a_column_is_as_wide_as_it_says_or_fills_what_is_left(
    line: Callable[[], ft.Container], gutters: list[int]
) -> None:
    cells = _cells(line())
    assert [c.width for c in cells] == [*gutters, 90, None, 150]
    assert [bool(c.expand) for c in cells[len(gutters) :]] == [False, True, False]


def _hover(row: DataTableRow, entering: bool) -> None:
    """Drive the row's hover handler the way Flet does."""
    row._on_hover(SimpleNamespace(control=row, data="true" if entering else "false"))


class TestHoverRevealedCells:
    """Row actions that only appear under the pointer.

    A table where every row shows its buttons reads as a wall of controls.
    Revealing them on hover keeps the data legible, but only if the row does
    not change size as the pointer crosses it.
    """

    def _row_with_action(self) -> tuple[DataTableRow, ft.Container]:
        action = ft.Container(content=ft.Text("Load"))
        action.reveal_on_hover = True
        row = DataTableRow(COLUMNS, ["6643", "FID FRDM 2040", action])
        return row, action

    def test_an_action_shows_and_works_only_under_the_pointer(self) -> None:
        """Invisible but still live would let the pointer trip an action the
        user cannot see. ``visible`` stays as it is: collapsing the control
        would change the row height as the pointer moves down the table,
        which reads as the whole table twitching."""
        row, action = self._row_with_action()
        seen = [(action.opacity, action.disabled, action.visible)]
        for entering in (True, False):
            _hover(row, entering)
            seen.append((action.opacity, action.disabled, action.visible))

        assert seen == [(0, True, True), (1, False, True), (0, True, True)]

    def test_an_unmarked_control_is_left_alone(self) -> None:
        plain = ft.Container(content=ft.Text("Always"))
        row = DataTableRow(COLUMNS, ["6643", "FID FRDM 2040", plain])

        _hover(row, True)
        _hover(row, False)

        assert plain.opacity is None or plain.opacity == 1
        assert plain.disabled is not True

    def test_an_action_can_opt_back_in_to_staying_visible(self) -> None:
        """An action in flight (a spinner mid-load) clears its own flag so it
        does not vanish when the pointer wanders off."""
        row, action = self._row_with_action()
        _hover(row, True)

        action.reveal_on_hover = False
        _hover(row, False)

        assert action.opacity == 1


class TestARowWithAFieldIsNotRepaintedUnderThePointer:
    """Repainting a row (its hover tint) rebuilds what it holds: an open
    menu closes as the pointer moves down onto it, a field being typed in
    loses its place. A row holding one is left as it is."""

    @pytest.mark.parametrize(
        "field",
        [
            pytest.param(lambda: ft.Dropdown(options=[]), id="dropdown"),
            pytest.param(lambda: ft.TextField(), id="text_field"),
        ],
    )
    def test_it_is_never_tinted(self, field: Any) -> None:
        held = ft.Row([ft.Container(content=field())])
        row = DataTableRow(COLUMNS, ["6643", "FID FRDM 2040", held])

        _hover(row, True)

        assert row.bgcolor == row._default_bgcolor

    def test_a_plain_row_still_is(self) -> None:
        row = DataTableRow(COLUMNS, VALUES)

        _hover(row, True)

        assert row.bgcolor != row._default_bgcolor

    def test_its_hover_actions_still_show(self) -> None:
        """Only the tint is left out: an action revealed under the pointer
        still is."""
        action = ft.Container(content=ft.Text("Save"))
        action.reveal_on_hover = True
        held = ft.Row([ft.TextField(), action])
        row = DataTableRow(COLUMNS, ["6643", "FID FRDM 2040", held])

        _hover(row, True)

        assert action.opacity == 1

    def test_an_expandable_row_with_a_field_is_not_tinted_either(self) -> None:
        line = _expandable_row(["6643", "FID FRDM 2040", ft.Dropdown(options=[])])
        assert line.on_hover is None


def _rendered_first_cells(table: DataTable) -> list[str]:
    """First-column text of each rendered row, in display order."""
    body = table._data_content
    texts = []
    for row in body.controls:
        cell = row.content.controls[0]
        texts.append(cell.content.value)
    return texts


class TestSortableColumns:
    """Clicking a header sorts client-side; everything index-based follows."""

    def _table(self, **kwargs) -> DataTable:
        columns = [
            DataTableColumn("Name", width=100),
            DataTableColumn("Amount", width=80, alignment="right"),
        ]
        rows = [
            ["banana", "$1,200.00"],
            ["apple", "$90.00"],
            ["cherry", "—"],
        ]
        return DataTable(columns=columns, rows=rows, **kwargs)

    def test_click_sorts_ascending_then_descending(self) -> None:
        table = self._table()
        table._on_sort(0)
        assert _rendered_first_cells(table) == ["apple", "banana", "cherry"]
        table._on_sort(0)
        assert _rendered_first_cells(table) == ["cherry", "banana", "apple"]

    def test_money_sorts_numerically_with_blanks_last(self) -> None:
        table = self._table()
        table._on_sort(1)
        # $90 before $1,200 (numeric, not lexicographic); the dash sorts last.
        assert _rendered_first_cells(table) == ["apple", "banana", "cherry"]
        # Descending flips the values but the blank still loses.
        table._on_sort(1)
        assert _rendered_first_cells(table) == ["banana", "apple", "cherry"]

    def test_row_click_reports_the_original_index_after_sorting(self) -> None:
        clicked: list[int] = []
        table = self._table(on_row_click=clicked.append)
        table._on_sort(0)  # display order: apple(1), banana(0), cherry(2)
        body = table._data_content
        body.controls[0].on_click(None)  # topmost displayed row
        assert clicked == [1]  # "apple" was original row 1

    def test_pinned_last_rows_stay_at_the_bottom(self) -> None:
        columns = [DataTableColumn("Name", width=100)]
        rows = [["banana"], ["apple"], ["Total"]]
        table = DataTable(columns=columns, rows=rows, pinned_last_rows=1)
        table._on_sort(0)
        assert _rendered_first_cells(table) == ["apple", "banana", "Total"]

    def test_column_picker_hides_and_shows_columns(self) -> None:
        columns = [
            DataTableColumn("Name", width=100, hideable=False),
            DataTableColumn("Amount", width=80),
            DataTableColumn("Account", width=80, visible=False),
        ]
        rows = [["a", "$1.00", "Checking"]]
        table = DataTable(columns=columns, rows=rows, column_picker=True)
        # ships with Account hidden: Name + Amount cells + picker gutter
        body = table._data_content
        assert len(body.controls[0].content.controls) == 3
        table._toggle_column(2)
        assert len(table._data_content.controls[0].content.controls) == 4
        # non-hideable Name is not offered in the menu
        menu = table._picker_cell().content
        assert [item.text for item in menu.items] == ["Amount", "Account"]

    def test_column_picker_guards_last_column_and_clears_hidden_sort(self) -> None:
        columns = [
            DataTableColumn("Name", width=100),
            DataTableColumn("Amount", width=80),
        ]
        table = DataTable(
            columns=columns,
            rows=[["b", "$2.00"], ["a", "$1.00"]],
            column_picker=True,
            initial_sort=1,
        )
        table._toggle_column(1)  # hide the active sort column
        assert table._sort_column is None
        assert _rendered_first_cells(table) == ["b", "a"]  # natural order back
        table._toggle_column(0)  # only column left: refuses to hide
        assert table._col_visible[0] is True

    def test_initial_sort_orders_rows_on_first_render(self) -> None:
        table = self._table(initial_sort=0)
        assert _rendered_first_cells(table) == ["apple", "banana", "cherry"]
        # Re-clicking the initial column flips to descending, as usual.
        table._on_sort(0)
        assert _rendered_first_cells(table) == ["cherry", "banana", "apple"]

    def test_initial_sort_descending_and_bogus_index_ignored(self) -> None:
        table = self._table(initial_sort=0, initial_sort_desc=True)
        assert _rendered_first_cells(table) == ["cherry", "banana", "apple"]
        untouched = self._table(initial_sort=99)
        assert _rendered_first_cells(untouched) == ["banana", "apple", "cherry"]

    def test_unsortable_column_click_is_a_no_op(self) -> None:
        columns = [
            DataTableColumn("Name", width=100),
            DataTableColumn("Actions", width=80),
        ]
        rows = [
            ["b", ft.Row([])],
            ["a", ft.Row([])],
        ]
        table = DataTable(columns=columns, rows=rows)
        table._on_sort(1)  # no extractable keys: ignored
        assert _rendered_first_cells(table) == ["b", "a"]

    def test_control_cells_sort_by_their_text(self) -> None:
        from app.components.frontend.controls.table import TableNameText

        columns = [DataTableColumn("Name", width=100)]
        rows = [[TableNameText("zeta")], [TableNameText("alpha")]]
        table = DataTable(columns=columns, rows=rows)
        table._on_sort(0)
        assert _rendered_first_cells(table) == ["alpha", "zeta"]

    def test_explicit_data_key_outranks_the_displayed_text(self) -> None:
        """Humanized dates display one way and must sort another. "Aug 1,
        2026" collates BEFORE "Sep 21, 2025" alphabetically, so a date
        column that sorted on its own display text put next year's bills
        above last year's in both directions. ``.data`` carries the ISO
        string and has to win over ``.value`` for that to come out right.
        """
        from app.components.frontend.dashboard.modals.modal_sections import (
            date_cell,
        )

        dates = ["2025-09-21", "2026-08-15", "2019-07-02", ""]
        table = DataTable(
            columns=[DataTableColumn("Next due", width=120)],
            rows=[[date_cell(d)] for d in dates],
        )
        table._on_sort(0)
        assert _rendered_first_cells(table) == [
            "Jul 2, 2019",
            "Sep 21, 2025",
            "Aug 15, 2026",
            "",  # undated rows lose in both directions
        ]
        table._on_sort(0)
        assert _rendered_first_cells(table) == [
            "Aug 15, 2026",
            "Sep 21, 2025",
            "Jul 2, 2019",
            "",
        ]


class TestSortAffordance:
    """Sortability must be visible before the first click."""

    def _headers(self, table: DataTable) -> list[ft.Container]:
        # .content twice: the skeleton's header HOST, then the header.
        return list(table.content.controls[0].content.content.controls)

    def _interactive(self, table: DataTable, index: int = 0) -> ft.Container:
        """The tight clickable label+glyph container inside a header cell."""
        return self._headers(table)[index].content

    def test_sortable_headers_carry_the_faint_sort_glyph(self) -> None:
        table = DataTable(
            columns=[DataTableColumn("Name", width=100)], rows=[["a"], ["b"]]
        )
        interactive = self._interactive(table)
        assert interactive.content.controls[1].name == ft.Icons.UNFOLD_MORE
        assert interactive.on_click is not None

    def test_hover_target_hugs_the_label_not_the_cell(self) -> None:
        """An expanding column's cell can span half the table; the click
        target must be the label, not a mystery bar that wide."""
        table = DataTable(
            columns=[DataTableColumn("Payee")],  # width-less -> expands
            rows=[["a"], ["b"]],
        )
        cell = self._headers(table)[0]
        assert cell.expand  # the CELL still fills the column...
        interactive = cell.content
        assert interactive.on_click is not None  # ...but the BUTTON is inside
        assert getattr(interactive, "expand", None) in (None, False)
        row = interactive.content
        assert isinstance(row, ft.Row) and row.tight

    def test_active_column_shows_a_directional_arrow(self) -> None:
        table = DataTable(
            columns=[DataTableColumn("Name", width=100)], rows=[["a"], ["b"]]
        )
        table._on_sort(0)
        icon = self._interactive(table).content.controls[1]
        assert icon.name == ft.Icons.ARROW_DROP_UP
        table._on_sort(0)
        icon = self._interactive(table).content.controls[1]
        assert icon.name == ft.Icons.ARROW_DROP_DOWN

    def test_button_columns_get_no_glyph_and_no_click(self) -> None:
        table = DataTable(
            columns=[DataTableColumn("Actions", width=100)],
            rows=[[ft.Row([])], [ft.Row([])]],
        )
        header = self._headers(table)[0]
        assert header.on_click is None
        assert not isinstance(header.content, ft.Container)  # bare label


class TestPerRowSelectability:
    """A row that cannot participate in selection must not offer a
    checkbox.

    All Accounts interleaves trades with transactions, and the bulk
    actions apply only to transactions. The old shape gave every row a
    checkbox and silently ignored checked trades - and because trades
    sorted to the TOP of the register (newest trade beat the newest
    transaction by three days), ticking the first rows did nothing at
    all: no buttons, no feedback, reads as broken.
    """

    def _table(self, selectable_flags: list[bool]) -> DataTable:
        return DataTable(
            columns=[DataTableColumn("Name", width=100)],
            rows=[[f"row{i}"] for i in range(len(selectable_flags))],
            selectable=True,
            row_selectable=lambda i, flags=selectable_flags: flags[i],
        )

    def test_an_unselectable_row_gets_no_checkbox(self) -> None:
        table = self._table([True, False, True])
        body = table._data_content
        boxes = [
            row.content.controls[0].content.__class__.__name__
            if hasattr(row.content.controls[0], "content")
            else row.content.controls[0].__class__.__name__
            for row in body.controls
        ]
        assert boxes[0] == "SelectionCheckbox"
        assert boxes[1] != "SelectionCheckbox"
        assert boxes[2] == "SelectionCheckbox"

    @pytest.mark.parametrize(
        ("row_selectable", "taken"),
        [(lambda i: i != 1, {0, 2}), (None, {0, 1, 2})],
        ids=["the_selectable", "every_row_with_no_rule"],
    )
    def test_select_all_takes(
        self, row_selectable: Callable[[int], bool] | None, taken: set[int]
    ) -> None:
        seen: list[set[int]] = []
        table = DataTable(
            columns=[DataTableColumn("Name", width=100)],
            rows=[["a"], ["b"], ["c"]],
            selectable=True,
            row_selectable=row_selectable,
            on_selection_change=seen.append,
        )
        table._toggle_all(True)
        assert seen[-1] == taken

    def test_header_checkbox_fills_from_the_selectable_count(self) -> None:
        """Two of three rows selectable: selecting both must read as
        'all selected', not stuck at two-thirds forever."""
        table = self._table([True, False, True])
        table._toggle_row(0, True)
        table._toggle_row(2, True)
        header = table._selection_header_cell()
        assert header.content.value is True


class TestTheTableKeepsItsScrollContainer:
    """New data mutates the mounted ListView; it never replaces it.

    Scroll position lives in the Flutter element behind the ListView, so
    the ONLY way to keep it is to keep the instance. Every edit in the
    register used to build a brand-new DataTable (and every sort built a
    new ListView inside this one), which is why any update snapped the
    view back to the top. ``_toggle_expand`` already mutates in place for
    exactly this reason - these tests make that the rule, not the
    exception.
    """

    def _table(self, rows=None, **kwargs):
        return DataTable(
            columns=COLUMNS,
            rows=rows if rows is not None else [VALUES, ["A", "B", "$2.00"]],
            expand=True,
            **kwargs,
        )

    @pytest.mark.parametrize(
        ("change", "rows"),
        [
            pytest.param(lambda t: t.set_rows([["X", "Y", "$9.00"]]), 1, id="new_rows"),
            pytest.param(lambda t: t._on_sort(0), 2, id="a_sort"),
            pytest.param(lambda t: t._toggle_column(1), 2, id="a_column_toggled"),
        ],
    )
    def test_a_change_keeps_the_same_listview(
        self, change: Callable[[DataTable], None], rows: int
    ) -> None:
        """And the same root: replacing any ancestor remounts the subtree
        and Flutter forgets the offset. The skeleton is built once and only
        its hosts' contents change."""
        table = self._table(column_picker=True)
        root, lv = table.content, table._data_content
        assert isinstance(lv, ft.ListView)

        change(table)

        assert table.content is root
        assert table._data_content is lv
        assert len(lv.controls) == rows

    def test_sort_choice_survives_new_data(self) -> None:
        """The user sorted by a column; an edit refreshing the rows must
        not silently unsort the table."""
        table = self._table(rows=[["b", "x", "$1.00"], ["a", "y", "$2.00"]])
        table._on_sort(0)  # ascending by first column

        table.set_rows([["d", "x", "$1.00"], ["c", "y", "$2.00"]])

        first_cell = _cells(table._data_content.controls[0])[0]
        text = first_cell.content
        assert getattr(text, "value", None) == "c"

    def test_empty_and_back_recovers(self) -> None:
        table = self._table()
        table.set_rows([])
        # placeholder shown, no crash
        assert not isinstance(table._data_content, ft.ListView)

        table.set_rows([VALUES])

        assert isinstance(table._data_content, ft.ListView)
        assert len(table._data_content.controls) == 1

    @pytest.mark.parametrize("carried", [None, {1}])
    def test_set_rows_keeps_only_the_selection_it_is_handed(
        self, carried: set[int] | None
    ) -> None:
        table = self._table(selectable=True)
        table._selected = {0}
        given = {} if carried is None else {"selected_indices": carried}

        table.set_rows([VALUES, ["A", "B", "$2.00"]], **given)

        assert table._selected == (carried or set())

    def test_set_rows_can_swap_the_expand_builder(self) -> None:
        """The register's expand pane closes over the fetched rows, so a
        data refresh must be able to hand the table the new closure - and
        stale expand panels must not survive into the new data."""
        table = self._table(expandable_content=lambda i: ft.Text("old"))
        table._expand_cache[0] = ft.Text("cached")
        table._expanded.add(0)

        new_builder = lambda i: ft.Text("new")  # noqa: E731
        table.set_rows([VALUES], expandable_content=new_builder)

        assert table._expandable_content is new_builder
        assert table._expand_cache == {}
        assert table._expanded == set()


class TestExpandNeverChangesScrollMode:
    """An expandable table must never flip the ListView's item_extent.

    The flip (fixed extent while collapsed, none while a panel is open)
    swaps Flutter's sliver type, and at scroll depth the swap re-anchors
    the viewport ~ten rows off. Correcting it with scroll_to was worse:
    ensure-visible aligns EVERY ancestor scrollable, so the whole tab
    jerked horizontally (confirmed live, both). The fix removes the
    cause: expandable tables carry the fixed height on each ROW and the
    ListView stays in one sliver mode for its whole life. Tables without
    expandable rows keep the true item_extent fast path - they can never
    flip.
    """

    def _table(self, expandable=True):
        return DataTable(
            columns=COLUMNS,
            rows=[[f"r{i}", "x", "$1.00"] for i in range(6)],
            expand=True,
            item_extent=40,
            expandable_content=(lambda i: ft.Text("detail")) if expandable else None,
        )

    def test_an_expandable_table_never_sets_a_sliver_extent(self) -> None:
        """Its rows carry the fixed height instead."""
        table = self._table()
        assert all(c.height == 40 for c in table._data_content.controls)
        extents = [table._data_content.item_extent]
        for _ in ("expanded", "collapsed"):
            table._toggle_expand(2)
            extents.append(table._data_content.item_extent)
        assert extents == [None, None, None]

    def test_the_panel_itself_is_not_height_capped(self) -> None:
        """The whole reason the extent could not stay on the sliver: the
        expansion panel is taller than a row and must not be clipped."""
        table = self._table()
        table._toggle_expand(2)
        panel = table._expand_widgets[2]
        assert panel.height is None

    def test_a_plain_table_keeps_the_analytic_fast_path(self) -> None:
        table = self._table(expandable=False)
        assert table._data_content.item_extent == 40


class TestOneHoverAtATime:
    """The hover tint self-heals instead of trusting exit events.

    The tint is Python state cleared by pointer-EXIT - but a virtualized
    row that scrolls out from under the pointer unmounts before its exit
    event fires, so the tint sticks and rides back in with the row
    (confirmed live: four rows wearing it at once). The table now owns
    the invariant: entering any row clears the previous holder.
    """

    def _table(self):
        return DataTable(
            columns=COLUMNS,
            rows=[[f"r{i}", "x", "$1.00"] for i in range(4)],
            expand=True,
        )

    def test_entering_a_row_clears_the_stuck_one(self) -> None:
        table = self._table()
        first, second = table._data_content.controls[0], table._data_content.controls[1]

        _hover(first, True)  # ...and the exit event never arrives
        tinted = first.bgcolor
        _hover(second, True)

        assert first.bgcolor == first._default_bgcolor
        assert second.bgcolor == tinted

    def test_a_normal_exit_still_works(self) -> None:
        table = self._table()
        first = table._data_content.controls[0]

        _hover(first, True)
        _hover(first, False)

        assert first.bgcolor == first._default_bgcolor

    def test_new_data_forgets_the_hovered_row(self) -> None:
        """set_rows swaps every row control; holding a reference to a
        dead one must not clear tints on rows no longer shown."""
        table = self._table()
        _hover(table._data_content.controls[0], True)

        table.set_rows([["X", "x", "$1.00"]])

        assert table._hovered_row is None


def test_cell_text_is_not_individually_selectable() -> None:
    """An individually selectable Text renders as a SelectableText, which
    owns the pointer and paints an I-beam - so a clickable row lost its
    click cursor and stopped reading as clickable. The enclosing
    SelectionArea provides selection instead, and the row's InkWell keeps
    the pointer.
    """
    cell = style_cell("House valued at $711,200", "primary")

    assert cell.selectable is False
