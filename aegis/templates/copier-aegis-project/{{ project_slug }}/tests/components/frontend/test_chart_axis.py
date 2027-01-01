"""Tests for the line-chart axis helpers.

These are the three things that decide whether a chart reads as a trend or as
a solid block: where the y-axis floor sits, how coarse the tick interval is,
and which x-positions get a label.
"""

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.modal_sections import (
    LineChartCard,
    LineSeries,
    axis_label_positions,
    chart_floor,
)
from tests.components.frontend._tree import found


@pytest.mark.parametrize(
    ("values", "floor"),
    [
        # Eight months of net worth in a 4% band: anchored at zero it draws
        # as a flat line on top of a filled slab.
        ([287_000.0, 293_000.0, 300_000.0], 285_700.0),
        # Zero span: without a pad the line lies on the axis and disappears.
        ([500.0, 500.0, 500.0], 475.0),
        ([42.0], 39.9),
        ([0.0, 0.0], 0.0),
        # Padding below a small low would say the account was overdrawn.
        ([1.0, 100.0], 0.0),
        ([-5_000.0, -1_000.0], -5_400.0),
        ([], 0.0),
    ],
    ids=["a tight band", "flat", "one point", "all zero", "low", "negative", "none"],
)
def test_the_floor_sits_just_under_the_low_point(
    values: list[float], floor: float
) -> None:
    assert chart_floor(values) == pytest.approx(floor)


@pytest.mark.parametrize(
    ("value_range", "step"),
    [
        (0, 5),
        (20, 5),
        (50, 10),
        (500, 50),
        (5_000, 1_000),
        (14_089, 5_000),
        (50_000, 10_000),
        (250_000, 50_000),
        # A fixed ceiling made this 100: 3,000 tick labels, nonsense on top.
        (300_000, 100_000),
        (5_000_000, 1_000_000),
    ],
)
def test_the_interval_is_round_and_grows_with_the_data(
    value_range: float, step: int
) -> None:
    assert LineChartCard._smart_step(value_range) == step


@pytest.mark.parametrize(
    ("count", "labelled"),
    [
        (0, []),
        (1, [0]),
        (3, [0, 1, 2]),
        (9, [0, 1, 2, 3, 4, 5, 6, 7, 8]),
        (17, [0, 2, 4, 6, 8, 10, 12, 14, 16]),
        # A tick at 88 and the forced last at 89 drew one on the other.
        (90, [0, 11, 22, 33, 44, 55, 66, 77, 89]),
    ],
)
def test_the_last_date_is_labelled_and_collides_with_none(
    count: int, labelled: list[int]
) -> None:
    assert axis_label_positions(count) == labelled


class TestSplitChartAnimation:
    """A polarity-split chart must not run Flet's implicit data animation.

    The lerp between old and new chart states interpolates the axis
    bounds and the gradient stops out of sync, so during the ~150ms
    settle the red 'below zero' band paints across the top of the plot
    (confirmed live on the Projected tab). A plain single-colour chart
    has nothing to mis-blend, so it keeps the default animation.
    """

    @pytest.mark.parametrize("split", [True, False])
    def test_only_a_split_chart_stands_still(self, split: bool) -> None:
        card = LineChartCard(
            title="t",
            x_labels=["2026-01-01", "2026-01-02"],
            series=[
                LineSeries(
                    label="s",
                    color="#17CCBF",
                    points=[(0, 5.0), (1, -5.0)],
                    fill=True,
                    split_y=0.0 if split else None,
                )
            ],
            min_y=-10.0,
        )

        (chart,) = found(card, ft.LineChart)
        if split:
            assert chart.animate.duration == 0
        else:
            assert chart.animate is None
