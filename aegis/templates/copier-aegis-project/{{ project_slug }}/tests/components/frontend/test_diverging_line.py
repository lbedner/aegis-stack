"""A line that is teal above zero and red below it.

The projection's old treatment coloured the WHOLE line by where it
ENDED - a forecast that dips underwater for a week but recovers reads
all-teal, and one that ends $10 short reads all-red. Polarity belongs on
the segments themselves: zero is the meaningful midpoint, and the days
below it are the entire point of the chart.

One series does it (a hard-stop vertical gradient on the stroke, cutoff
fills either side of zero), so tooltips and hover stay intact. Colour is
REINFORCEMENT here, not the only channel - sign is already encoded by
position against the axis - which is what keeps a teal/red pair
accessible.
"""

from types import SimpleNamespace
from typing import Any

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.finance_recurring_tab import (
    ProjectionPanel,
)
from app.components.frontend.dashboard.modals.modal_sections import (
    LineChartCard,
    LineSeries,
    diverging_stop,
)
from app.components.frontend.state import session_state
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._fakes import FakePage
from tests.components.frontend._tree import found

TEAL = "#17CCBF"
RED = "#EF4444"


@pytest.mark.parametrize(
    ("floor", "ceiling", "stop"),
    [
        # Zero sits three quarters of the way DOWN from the top.
        (-100, 300, 0.75),
        (50, 300, 1.0),
        (-300, -50, 0.0),
        (100, 100, 1.0),
    ],
    ids=["mixed", "all above", "all below", "flat"],
)
def test_the_color_changes_at_zeros_place_in_the_range(
    floor: float, ceiling: float, stop: float
) -> None:
    found = diverging_stop(floor=floor, ceiling=ceiling, split=0)
    assert min(max(found, 0.0), 1.0) == stop


def _line(tree: ft.Control) -> ft.LineChartData:
    """The one series of the one chart in ``tree``."""
    (chart,) = found(tree, ft.LineChart)
    (series,) = chart.data_series
    return series


def _card(points: list[tuple[int, float]], min_y: float) -> ft.LineChartData:
    card = LineChartCard(
        title="t",
        x_labels=[str(i) for i, _ in points],
        series=[
            LineSeries(
                label="Balance",
                color=TEAL,
                points=points,
                fill=True,
                split_y=0.0,
                split_below_color=RED,
            )
        ],
        min_y=min_y,
    )

    return _line(card)


class TestTheRenderedSeries:
    def test_a_mixed_range_gets_the_hard_stop_gradient(self) -> None:
        data = _card([(0, -100), (1, 300)], min_y=-100)
        gradient = data.gradient
        assert gradient is not None
        assert gradient.colors == [TEAL, TEAL, RED, RED]
        assert gradient.stops == [0.0, 0.75, 0.75, 1.0]
        # Top-to-bottom, or the fractions mean nothing.
        assert gradient.begin == ft.alignment.top_center
        assert gradient.end == ft.alignment.bottom_center

    def test_the_fills_meet_at_zero(self) -> None:
        """Below-line fill covers line-down-to-zero (the positive area),
        above-line fill covers line-up-to-zero (the negative area). Both
        cut at the split, so the tint always sits between the line and
        the axis - the area that IS the money."""
        data = _card([(0, -100), (1, 300)], min_y=-100)
        assert data.below_line_cutoff_y == 0.0
        assert data.above_line_cutoff_y == 0.0
        assert data.below_line_bgcolor is not None
        assert data.above_line_bgcolor is not None

    def test_an_all_positive_window_stays_a_plain_teal_line(self) -> None:
        """The 7d view of a healthy week must look exactly like it always
        has - no gradient machinery, no red anywhere."""
        data = _card([(0, 50), (1, 300)], min_y=0)
        assert data.gradient is None
        assert data.color == TEAL
        assert data.above_line_bgcolor is None

    def test_an_all_negative_window_is_a_solid_red_line(self) -> None:
        data = _card([(0, -300), (1, -50)], min_y=-300)
        assert data.gradient is None
        assert data.color == RED


async def test_the_projection_is_red_on_the_days_below_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Not colored whole by the FINAL balance, which drew a dip underwater
    that recovers all teal, and a $10 miss all red."""

    class Api:
        async def get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
            return {
                "as_of": "2026-09-01",
                "horizon_days": 2,
                "start_balance": 30_000,
                "end_balance": -10_000,
                "points": [
                    {"date": "2026-09-02", "amount": -40_000, "balance": -10_000}
                ],
            }

    monkeypatch.setattr(
        session_state,
        "get_session_state",
        lambda page: SimpleNamespace(api_client=Api()),
    )
    panel = ProjectionPanel(FakePage())
    await panel._load()

    line = _line(panel._body.content)
    assert line.gradient is not None
    assert line.gradient.colors[0] == Theme.Colors.SUCCESS
    assert line.gradient.colors[-1] == Theme.Colors.ERROR
    assert (line.below_line_cutoff_y, line.above_line_cutoff_y) == (0.0, 0.0)
