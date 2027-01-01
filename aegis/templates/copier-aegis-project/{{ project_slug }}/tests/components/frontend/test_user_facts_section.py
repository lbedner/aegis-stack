"""Pure helpers behind the saved-facts section of the AI modal's Memory tab."""

from typing import Any

import pytest

from app.components.frontend.dashboard.modals.user_facts_section import (
    fact_edit_payload,
    fact_row_cells,
)


@pytest.mark.parametrize(
    ("fact", "cells"),
    [
        (
            {
                "category": "finance",
                "fact": "House valued at $711,200",
                "saved_at": "2026-08-24T03:03:56+00:00",
            },
            ["finance", "House valued at $711,200", "2 hours ago"],
        ),
        ({}, ["general", "", "—"]),
    ],
    ids=["whole", "empty"],
)
def test_a_row_is_its_category_the_fact_and_its_age(
    fact: dict[str, Any], cells: list[str]
) -> None:
    assert fact_row_cells(fact, now_iso="2026-08-24T05:03:56+00:00") == cells


def test_an_edit_is_trimmed_and_keeps_its_category() -> None:
    assert fact_edit_payload(fact="  corrected  ", category="finance") == {
        "fact": "corrected",
        "category": "finance",
    }


def test_a_blank_edit_is_refused() -> None:
    """It would silently blank a fact: a delete nobody asked for."""
    with pytest.raises(ValueError, match="empty"):
        fact_edit_payload(fact="   ", category="finance")
