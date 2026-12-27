"""Parsing a pasted valuation series.

The real input is a block copied out of a listing site's history table.
Every line has to parse or raise: a silently dropped row is an invisible
dent in a net-worth chart, and whoever pasted it has no way to notice.
"""

from datetime import date

import pytest

from app.services.finance.domains.ledger.series_parsing import parse_series_lines


@pytest.mark.parametrize(
    ("pasted", "rows"),
    [
        (
            "Date\tThis home\nAug 2026\t$711.2K\nJul 2026\t$708.5K\nJun 2026\t$711.5K\n",
            [
                (date(2026, 8, 1), 71_120_000),
                (date(2026, 7, 1), 70_850_000),
                (date(2026, 6, 1), 71_150_000),
            ],
        ),
        (
            "2026-08-01,711200\n2026-07-01,708500\n",
            [(date(2026, 8, 1), 71_120_000), (date(2026, 7, 1), 70_850_000)],
        ),
        ("2026-08-01,$711,200.00", [(date(2026, 8, 1), 71_120_000)]),
        ("2026-08-01,1.2M", [(date(2026, 8, 1), 120_000_000)]),
    ],
)
def test_every_line_is_a_date_and_cents(
    pasted: str, rows: list[tuple[date, int]]
) -> None:
    assert parse_series_lines(pasted) == rows


@pytest.mark.parametrize(
    ("pasted", "told"),
    [
        # A header is skipped only before data; mid-series it is an error.
        ("Aug 2026\t$711.2K\nnonsense\nJul 2026\t$708.5K\n", "nonsense"),
        ("Aug 2026\n", "Expected a date and a value: 'Aug 2026'"),
        ("2026-08-01,about a lot", "about a lot"),
        ("   \n\n", "No valuations found"),
    ],
)
def test_a_line_it_cannot_read_is_named(pasted: str, told: str) -> None:
    with pytest.raises(ValueError, match=told):
        parse_series_lines(pasted)
