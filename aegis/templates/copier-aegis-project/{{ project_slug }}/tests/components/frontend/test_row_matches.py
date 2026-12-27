"""Client-side search, shared by the tabs that hold their whole dataset.

Bills & Income and Payees fetch everything (330 streams, 47 payees), so
they filter in memory. Both matched the NAME only while showing five or
six columns, so searching a category or an account came back empty and
read as "no such bill".

The register is deliberately NOT on this path: it pages at 100 rows of a
5,552-row account, so filtering what happens to be loaded would silently
miss the rest. That one searches server-side.
"""

from typing import Any

import pytest

from app.components.frontend.dashboard.modals.modal_sections import row_matches

ROW = ["Stop & Shop", "Food & Dining:Groceries", "TOTAL CHECKING (CHASE)"]


@pytest.mark.parametrize(
    ("query", "row", "found"),
    [
        pytest.param("", ROW, True, id="no_query"),
        pytest.param("   ", ROW, True, id="only_spaces"),
        pytest.param("stop", ROW, True, id="the_first_value"),
        pytest.param("groceries", ROW, True, id="a_later_value"),
        pytest.param("ChAsE", ROW, True, id="any_case"),
        pytest.param("zzz", ROW, False, id="nothing_like_it"),
        # Rows carry None for an unset category and ints for cents.
        pytest.param("500", [None, 500, "x"], True, id="a_number"),
        pytest.param("x", [None, 500, "x"], True, id="past_a_none"),
    ],
)
def test_a_query_is_looked_for_in_every_value(
    query: str, row: list[Any], found: bool
) -> None:
    assert row_matches(query, row) is found
