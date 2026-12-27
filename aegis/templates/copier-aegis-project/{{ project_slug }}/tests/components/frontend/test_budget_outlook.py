"""The Budget header: bills, budget, income, and the month's verdict.

The old strip led with flexible-spending percentages and an "On track"
count - process numbers. The question the tab exists to answer is "do
these settings clear the month", and that needs exactly four figures:
what comes in, what the bills take, what the budgets take, and the
signed remainder.
"""

import flet as ft

from app.components.frontend.dashboard.modals.finance_modal import (
    budget_stats_cells,
    equation_rows,
    outlook_chip,
    outlook_month_label,
    outlook_stats_cells,
    stat_detail_panel,
)
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._tree import texts

STATS = {
    "income_total": 500_000,
    "income_count": 3,
    "fixed_total": 220_000,
    "fixed_count": 12,
    "flexible_spent": 40_000,
    "flexible_allocated": 150_000,
    "flexible_count": 5,
    "days_left_in_period": 12,
    "month_net": 130_000,
    "trim_residual": 0,
}


class TestTheCells:
    def test_the_four_questions_in_order(self) -> None:
        """The verdict is the one cell allowed a colour in both directions:
        red when short, teal when clear - the month's answer, not decoration."""
        income, bills, budgets, month = budget_stats_cells(STATS)
        assert [income[0], bills[0], budgets[0], month[0]] == [
            "Income",
            "Bills",
            "Budgets",
            "This month",
        ]
        assert bills[1] == "$2,200.00" and "12 bills" in bills[2]
        assert budgets[1] == "$1,500.00" and "$400.00 spent" in budgets[2]
        assert month[1] == "+$1,300.00" and month[3] == Theme.Colors.PRIMARY

    def test_a_negative_month_is_red_and_says_what_budgets_cannot_fix(self) -> None:
        stats = {**STATS, "month_net": -50_000, "trim_residual": 30_000}
        *_, (_label, value, caption, color) = budget_stats_cells(stats)
        assert value == "-$500.00"
        assert color == Theme.Colors.ERROR
        assert "$300.00" in caption

        *_, month = budget_stats_cells({**stats, "trim_residual": 0})
        assert "short" in month[2].lower()


class TestGoalsInTheStrip:
    """GL-04: active goals' ask rides the Budgets cell as a caption line
    - no fifth cell, the strip is already width-tight at four."""

    def test_goals_join_the_budgets_caption(self) -> None:
        cells = budget_stats_cells({**STATS, "goals_total": 75_000, "goals_count": 2})
        budgets = next(c for c in cells if c[0] == "Budgets")
        assert "+ $750.00 to goals" in budgets[2]

    def test_no_goals_no_caption_noise(self) -> None:
        for stats in (STATS, {**STATS, "goals_total": 0, "goals_count": 0}):
            budgets = next(c for c in budget_stats_cells(stats) if c[0] == "Budgets")
            assert "goals" not in budgets[2]


class TestTheMonthPager:
    """The header equation, paged into future months: bills at face value,
    the verdict chip strip naming the month that breaks."""

    ENTRY = {
        "period_month": 202610,
        "income_due": 1_405_028,
        "bills_due": 1_286_346,
        "budgets": 370_486,
        "goals": 27_273,
        "envelopes": 4_333,
        "month_net": -283_410,
        "start_balance": 120_000,
        "end_balance": -163_410,
    }

    def test_month_label(self) -> None:
        assert outlook_month_label(202610) == "October 2026"
        assert outlook_month_label(202701) == "January 2027"

    def test_future_month_cells_mirror_the_header_shape(self) -> None:
        cells = outlook_stats_cells(self.ENTRY)
        assert [c[0] for c in cells] == ["Income", "Bills", "Budgets", "October 2026"]
        income, bills, budgets, verdict = cells
        assert income[1] == "$14,050.28"
        assert "due" in income[2]
        assert bills[1] == "$12,863.46"
        assert budgets[1] == "$3,704.86"
        assert "+ $272.73 to goals" in budgets[2]
        assert verdict[1] == "-$2,834.10"
        assert verdict[3] == Theme.Colors.ERROR
        assert "ends around -$1,634.10" in verdict[2]

    def test_a_good_future_month_wears_the_accent(self) -> None:
        cells = outlook_stats_cells({**self.ENTRY, "month_net": 166_590})
        verdict = cells[3]
        assert verdict[1] == "+$1,665.90"
        assert verdict[3] == Theme.Colors.PRIMARY

    def test_chips_carry_the_ending_balance_not_the_rate(self) -> None:
        """The chip answers "can I pay that month" - the projected cash
        it ENDS with, compounded from today's real balance. Red means
        literally out of money, not merely a negative month."""
        label, color = outlook_chip(self.ENTRY)
        assert label == "Oct -$1,634"
        assert color == Theme.Colors.ERROR
        label, color = outlook_chip({**self.ENTRY, "end_balance": 124_000})
        assert label == "Oct $1,240"
        assert color == ft.Colors.ON_SURFACE_VARIANT


class TestEverythingElseCell:
    """The sixth term gets its own cell - it was bigger than the budgets
    figure when discovered, and a caption cannot carry the load-bearing
    number of the page. Hidden entirely at zero (fresh installs keep the
    four-cell strip)."""

    def test_the_cell_appears_with_the_observed_rate(self) -> None:
        cells = budget_stats_cells({**STATS, "everything_else": 794_400})
        labels = [c[0] for c in cells]
        assert labels == ["Income", "Bills", "Budgets", "Everything else", "This month"]
        cell = next(c for c in cells if c[0] == "Everything else")
        assert cell[1] == "$7,944.00"
        assert "observed" in cell[2]

    def test_the_outlook_strip_gains_it_too(self) -> None:
        entry = {**TestTheMonthPager.ENTRY, "everything_else": 794_400}
        cells = outlook_stats_cells(entry)
        labels = [c[0] for c in cells]
        assert "Everything else" in labels
        assert labels[-1] == "October 2026"


class TestStatPopups:
    """Click a header cell, get its rows: one shared popup, five feeds.

    The equation feed is built client-side from the SAME stats dict the
    cells render from, so the popup can never disagree with the strip."""

    def test_equation_rows_state_the_whole_arithmetic(self) -> None:
        stats = {
            "income_total": 1_000_000,
            "fixed_total": 563_896,
            "flexible_allocated": 289_439,
            "goals_total": 10_000,
            "envelopes_total": 4_333,
            "everything_else": 375_156,
            "month_net": -242_824,
        }
        rows = equation_rows(stats)
        assert [(r["label"], r["value"]) for r in rows] == [
            ("Income", 1_000_000),
            ("Bills", -563_896),
            ("Budgets", -289_439),
            ("Goals", -10_000),
            ("Envelopes", -4_333),
            ("Everything else", -375_156),
            ("This month", -242_824),
        ]

    def test_zero_terms_stay_out_of_the_equation(self) -> None:
        stats = {
            "income_total": 1_000_000,
            "fixed_total": 563_896,
            "flexible_allocated": 289_439,
            "goals_total": 0,
            "envelopes_total": 0,
            "everything_else": 0,
            "month_net": 146_665,
        }
        labels = [r["label"] for r in equation_rows(stats)]
        assert "Goals" not in labels
        assert "Envelopes" not in labels
        assert "Everything else" not in labels
        assert labels[-1] == "This month"

    def test_the_panel_renders_rows_and_footer(self) -> None:
        panel = stat_detail_panel(
            "Everything else",
            [
                {"label": "Dentist", "value": 73_209, "caption": "3 rows"},
                {"label": "Cash & ATM", "value": 22_000, "caption": "6 rows"},
            ],
            footer="May - Jul 2026 average",
        )

        rendered = " ".join(texts(panel))
        assert "Dentist" in rendered
        assert "$732.09" in rendered
        assert "3 rows" in rendered
        assert "May - Jul 2026 average" in rendered
