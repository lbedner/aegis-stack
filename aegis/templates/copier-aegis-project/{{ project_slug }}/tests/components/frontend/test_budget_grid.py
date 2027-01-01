"""Budget lines flow three to a row instead of stacking.

Every line was a full-width row, so a dozen budget lines meant a dozen
rows of mostly empty width and a page of scrolling. Each line is a
label, a small progress bar and two numbers.
"""

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.finance_modal import (
    budget_lines_grid,
    compact_budget_row,
)
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._tree import found, texts, walk


def test_every_line_is_in_the_grid_three_to_a_row() -> None:
    rows: list[ft.Control] = [ft.Container() for _ in range(7)]
    cells = budget_lines_grid(rows).controls
    assert [cell.content for cell in cells] == rows
    assert all(cell.col == {"sm": 12, "md": 6, "lg": 4} for cell in cells)


@pytest.mark.parametrize(
    ("allocated", "spent", "status", "percent", "bar", "color"),
    [
        (139_882, 40_617, "good", "29%", 0.29, ft.Colors.ON_SURFACE_VARIANT),
        (100_000, 90_000, "warn", "90%", 0.9, Theme.Colors.WARNING),
        # The bar clamps (Flet has no over-100 concept); the number must
        # not lie.
        (139_882, 179_882, "critical", "129%", 1.0, Theme.Colors.ERROR),
        (0, 1_000, "critical", "100%", 1.0, Theme.Colors.ERROR),
        (0, 0, "good", "0%", 0.0, ft.Colors.ON_SURFACE_VARIANT),
    ],
    ids=["healthy", "close", "over", "no limit", "nothing at all"],
)
def test_a_line_shows_its_percent_and_colours_only_trouble(
    allocated: int, spent: int, status: str, percent: str, bar: float, color: str
) -> None:
    row = compact_budget_row("Groceries", allocated, spent, status)

    (shown,) = [n for n in walk(row) if str(getattr(n, "value", "")).endswith("%")]
    assert (shown.value, shown.color) == (percent, color)
    (strip,) = found(row, ft.ProgressBar)
    assert strip.value == pytest.approx(bar, abs=0.005)


def test_a_line_names_its_category_and_its_figures() -> None:
    shown = texts(compact_budget_row("Groceries", 139_882, 40_617, "good"))
    assert {"Groceries", "$406.17 of $1,398.82"} <= set(shown)
