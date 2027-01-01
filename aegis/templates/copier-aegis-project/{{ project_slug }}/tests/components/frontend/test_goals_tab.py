"""The Goals sub-tab's pure pieces.

Card copy (amounts line, ETA caption), the Close-the-gap row copy for
both row kinds, the linkable-account options, and the dollars parser -
everything the tab renders that can be tested without a page.
"""

from typing import Any

import pytest

from app.components.frontend.dashboard.modals.finance_modal import (
    close_gap_row_copy,
    contribution_preview,
    dollars_to_cents,
    envelope_card,
    goal_amounts_line,
    goal_eta_caption,
    goal_shortfall_caption,
    linkable_account_options,
    savings_goal_card,
    target_note_copy,
)
from app.components.frontend.dashboard.modals.finance_modal.budget_panel.goal_editor import (
    _months_or_zero,
)
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._tree import accent_texts, rendered

GOAL = {
    "account_id": 71,
    "name": "Vacation",
    "funding": "virtual",
    "status": "active",
    "target_amount": 300_000,
    "target_date": "2027-06-01",
    "monthly_contribution": 25_000,
    "balance": 120_000,
    "progress": 0.4,
    "monthly_need": 25_000,
    "eta": "2027-06-01",
}


ENVELOPE = {
    "account_id": 91,
    "name": "Allowance",
    "balance": 2_750,
    "monthly_credit": 4_000,
    "auto_credit": True,
}


def _goal_card(**fields: Any) -> Any:
    return savings_goal_card(
        {**GOAL, **fields},
        on_contribute=lambda: None,
        on_toggle_pause=lambda: None,
        on_edit=lambda: None,
        on_remove=lambda: None,
    )


def _envelope_card(**fields: Any) -> Any:
    return envelope_card(
        {**ENVELOPE, **fields},
        on_spend=lambda: None,
        on_credit=lambda: None,
        on_edit=lambda: None,
        on_remove=lambda: None,
    )


def test_amounts_line() -> None:
    assert goal_amounts_line(GOAL) == "$1,200.00 of $3,000.00"


@pytest.mark.parametrize(
    ("fields", "caption"),
    [
        ({}, "$250.00/mo · lands Jun 1, 2027"),
        ({"eta": None, "monthly_need": 0}, "$0.00/mo · at this rate: never"),
        ({"status": "paused"}, "Paused"),
        ({"status": "reached"}, "Reached"),
        # A full balance reads as reached even before the status flips.
        ({"progress": 1.0}, "Reached"),
        (
            {
                "contribution_kind": "percent_income",
                "contribution_pct_bps": 1_000,
                "monthly_need": 82_000,
            },
            "$820.00/mo (10% of income) · lands Jun 1, 2027",
        ),
        (
            {"contribution_kind": "surplus", "monthly_need": 40_000, "eta": None},
            "$400.00/mo (surplus) · at this rate: never",
        ),
    ],
)
def test_a_goals_caption_is_its_rule_and_where_it_lands(
    fields: dict[str, Any], caption: str
) -> None:
    assert goal_eta_caption({**GOAL, **fields}) == caption


@pytest.mark.parametrize(
    ("kind", "value", "income", "preview"),
    [
        ("percent_income", "10", 820_000, "10% of $8,200.00/mo = $820.00/mo"),
        ("percent_income", "12.5%", 820_000, "12.5% of $8,200.00/mo = $1,025.00/mo"),
        ("percent_income", "ten", 820_000, "Enter a percent, e.g. 10"),
        (
            "percent_income",
            "10",
            0,
            "10% of no confirmed income = $0.00/mo - confirm a paycheck "
            "under Bills & Income first.",
        ),
        (
            "surplus",
            "",
            820_000,
            "Sweeps whatever the month has left after bills, budgets, and higher goals.",
        ),
        ("fixed", "250", 820_000, ""),
    ],
)
def test_the_dialog_previews_the_rule_with_its_base(
    kind: str, value: str, income: int, preview: str
) -> None:
    """The support question a percent rule gets is always '10% of WHAT'."""
    assert contribution_preview(kind, value, income_total=income) == preview


def test_the_card_carries_the_facts() -> None:
    shown = rendered(_goal_card())
    # Budget-line geometry: the percent sits top-right, like a limit.
    for fact in ("Vacation", "$1,200.00 of $3,000.00", "lands Jun 1, 2027", "40%"):
        assert fact in shown
    assert "linked" not in shown.lower()
    assert "linked" in rendered(_goal_card(funding="linked")).lower()


def test_the_card_offers_to_pause_or_to_resume() -> None:
    assert "Resume" not in rendered(_goal_card())
    assert "Pause" in rendered(_goal_card())
    assert "Resume" in rendered(_goal_card(status="paused"))


@pytest.mark.parametrize(
    ("trim", "copy"),
    [
        (
            {"kind": "pause_goal", "label": "Vacation", "recovered": 25_000},
            ("Pause Vacation", "+$250.00", "on hold until you resume it"),
        ),
        (
            {
                "kind": "cut_budget",
                "label": "Dining out",
                "cut": 4_500,
                "allocated_amount": 30_000,
                "suggested_amount": 25_500,
            },
            ("Dining out", "-$45.00", "$300.00 -> $255.00"),
        ),
    ],
)
def test_closing_the_gap_says_what_each_row_gives_back(
    trim: dict[str, Any], copy: tuple[str, str, str]
) -> None:
    assert close_gap_row_copy(trim) == copy


def test_only_a_visible_asset_account_can_be_linked() -> None:
    """A debt is not a dream, and goals don't nest."""

    def account(**fields: Any) -> dict[str, Any]:
        return {
            "id": 1,
            "name": "Savings",
            "account_type": "savings",
            "classification": "asset",
            **fields,
        }

    options = linkable_account_options(
        [
            account(),
            account(id=2, account_type="credit_card", classification="liability"),
            account(id=3, account_type="goal"),
            account(id=4, is_hidden=True),
        ]
    )
    assert options == [("1", "Savings")]


@pytest.mark.parametrize(
    ("raw", "cents"),
    [
        ("3,000", 300_000),
        ("$1,200.50", 120_050),
        (" 12 ", 1_200),
        ("", None),
        ("a lot", None),
        (None, None),
    ],
)
def test_dollars_are_read_as_people_type_them(
    raw: str | None, cents: int | None
) -> None:
    assert dollars_to_cents(raw) == cents


def test_an_envelope_card_shows_what_is_in_it_and_its_standing_credit() -> None:
    shown = rendered(_envelope_card())
    for fact in ("Allowance", "$27.50", "+$40.00/mo"):
        assert fact in shown
    assert "+$40.00/mo" not in rendered(_envelope_card(auto_credit=False))


def test_an_overdrawn_envelope_reads_red() -> None:
    red = accent_texts(_envelope_card(balance=-1_250), Theme.Colors.ERROR)
    assert red == ["-$12.50"]


@pytest.mark.parametrize(
    ("kind", "months", "target", "note"),
    [
        ("fixed", "", 300_000, ""),
        ("months_of_expenses", "3", 900_000, "3 months of expenses = $9,000.00"),
        *(
            ("months_of_expenses", raw, 900_000, "Enter a number of months, e.g. 3")
            for raw in ("", "soon", "0", "-3")
        ),
    ],
)
def test_a_relative_target_says_what_it_comes_to(
    kind: str, months: str, target: int, note: str
) -> None:
    """The number is the server's; this only decides how to say it."""
    assert target_note_copy(kind, months, target) == note


def test_nothing_to_size_against_says_why_instead_of_zero() -> None:
    line = target_note_copy("months_of_expenses", "3", 0)
    assert "Nothing to size against" in line
    assert "$0.00" not in line


@pytest.mark.parametrize(
    ("over", "caption"),
    [
        (0, ""),
        (-500, ""),
        (140_500, "Goals ask $1,405.00 more than this month has."),
    ],
)
def test_goals_that_outrun_the_month_name_the_gap(over: int, caption: str) -> None:
    assert goal_shortfall_caption(over) == caption


@pytest.mark.parametrize(
    ("raw", "months"),
    [("3", 3), ("3.0", 3), (" 6 ", 6), ("", 0), ("soon", 0), ("-", 0)],
)
def test_the_months_field_is_read_once_for_preview_and_save(
    raw: str, months: int
) -> None:
    assert _months_or_zero(raw) == months
