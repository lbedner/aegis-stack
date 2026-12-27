"""Tests for ``app.core.formatting``.

Focused on ``format_relative_time`` since it has nontrivial branching and
parse-failure paths. The other formatters in this module
(``format_number``, ``format_cost``, ``format_percentage``) are too
trivial to test directly; their behavior is already covered transitively
by the CLI and dashboard tests that consume them.
"""

from datetime import UTC, datetime

import pytest

from app.core.formatting import (
    counted,
    format_bytes,
    format_clock,
    format_relative_time,
    format_span,
    format_value,
    is_local_path,
    safe_filename,
    site_path,
    split_matches,
)

NOW = datetime(2026, 5, 19, 12, 0, 0, tzinfo=UTC)


class TestFormatRelativeTime:
    @pytest.mark.parametrize(
        ("when", "reads"),
        [
            ("", "—"),
            (None, "—"),
            # Model columns are datetimes; callers pass them as they are.
            (datetime(2026, 5, 19, 11, 55, tzinfo=UTC), "5 minutes ago"),
            (datetime(2026, 5, 19, 9, 0), "3 hours ago"),
            ("2026-05-19T11:59:30+00:00", "just now"),
            ("2026-05-19T11:59:00+00:00", "1 minute ago"),
            ("2026-05-19T11:55:00+00:00", "5 minutes ago"),
            ("2026-05-19T11:00:00+00:00", "1 hour ago"),
            ("2026-05-19T09:00:00+00:00", "3 hours ago"),
            # Past a day, the absolute form observability already used.
            ("2026-05-15T08:30:00+00:00", "May 15 08:30"),
            # ``fromisoformat`` takes no ``Z`` on every Python we target.
            ("2026-05-19T11:55:00Z", "5 minutes ago"),
            # No offset is UTC, not an aware-against-naive crash.
            ("2026-05-19T11:55:00", "5 minutes ago"),
            # Raw, it stays visible for debugging; a dash would hide it.
            ("not-a-date", "not-a-date"),
        ],
    )
    def test_a_time_reads_as_how_long_ago_it_was(
        self, when: datetime | str | None, reads: str
    ) -> None:
        assert format_relative_time(when, now=NOW) == reads

    @pytest.mark.parametrize(
        ("when", "reads"),
        [
            ("2026-05-19T09:00:00+00:00", "3 hours ago"),  # under a day: as ever
            ("2026-05-18T12:00:00+00:00", "1 day ago"),
            ("2026-05-16T12:00:00+00:00", "3 days ago"),
            # 30 days over 30.44 rounds a real duration down to nothing.
            ("2026-04-19T12:00:00+00:00", "1 month ago"),
            ("2025-11-19T12:00:00+00:00", "6 months ago"),
            ("2024-05-19T12:00:00+00:00", "2 years ago"),
        ],
    )
    def test_coarse_keeps_counting_past_a_day(self, when: str, reads: str) -> None:
        """Opt-in mode for ages measured in months, not minutes.

        An installed model is typically months old, and "Jan 21 02:54"
        answers a question nobody asked - ``ollama list`` says "6 months
        ago" because that is the readable unit at that distance. Default
        behaviour is untouched so no existing caller shifts.
        """
        assert format_relative_time(when, now=NOW, coarse=True) == reads

    def test_without_a_now_it_reads_against_the_clock(self) -> None:
        assert format_relative_time(datetime.now(UTC).isoformat()) == "just now"


@pytest.mark.parametrize(
    ("size", "reads"),
    [
        (0, "0 B"),
        (512, "512 B"),
        (9_400_000, "9.0 MB"),
        (222_298_112, "212.0 MB"),
        (3 * 1024**3, "3.0 GB"),
    ],
)
def test_format_bytes_picks_the_unit_that_reads(size: int, reads: str) -> None:
    assert format_bytes(size) == reads


def test_format_span_reads_in_its_two_largest_units() -> None:
    assert format_span(8) == "8s"
    assert format_span(125) == "2m 5s"
    assert format_span(3720) == "1h 2m"
    assert format_span(90061) == "1d 1h"
    assert format_span(None) is None


def test_format_clock_reads_as_a_stopwatch() -> None:
    assert format_clock(0) == "00:00"
    assert format_clock(65.9) == "01:05"
    assert format_clock(3725) == "62:05"


def test_a_download_name_cannot_end_its_header() -> None:
    """A name bound for Content-Disposition cannot end the header or the
    quoted value: a newline there is header injection."""
    assert safe_filename('bad"\r\nSet-Cookie: x\\.pdf') == "badSet-Cookie: x.pdf"
    assert safe_filename('\r\n"', fallback="download") == "download"


# Each chart format's reading, for format_value and its browser twin
# (charts.js formatValue, tests/web/test_charts_js.py).
CHART_FORMATS = [
    (12.5, "percent", "12.5%"),
    (128 * 2**20, "bytes", "128.0 MB"),
    (2048, "bytes_per_second", "2.0 KB/s"),
    (512, "bytes_per_second", "512 B/s"),
    (1.24, "seconds", "1.2 s"),
    (70.4, "seconds", "70 s"),
    (-1234.5, "money", "-$1,234.50"),
    (1234, None, "1,234"),
]


@pytest.mark.parametrize(("value", "fmt", "expected"), CHART_FORMATS)
def test_a_charted_value_reads_in_its_charts_format(
    value: float, fmt: str | None, expected: str
) -> None:
    assert format_value(value, fmt) == expected


# A search's matches, for split_matches and its browser twin (app.js
# splitMatches, the client-side filter: tests/web/test_app_js.py).
MATCH_CASES = [
    (
        "Write failed, write again",
        "WRITE",
        [("Write", True), (" failed, ", False), ("write", True), (" again", False)],
    ),
    ("Write failed", "", [("Write failed", False)]),
    ("Write failed", "nothing", [("Write failed", False)]),
    ("a.b (c)", ".b (", [("a", False), (".b (", True), ("c)", False)]),
]


@pytest.mark.parametrize(("text", "query", "runs"), MATCH_CASES)
def test_split_matches_marks_every_match_whatever_its_case(
    text: str, query: str, runs: list[tuple[str, bool]]
) -> None:
    assert split_matches(text, query) == runs


@pytest.mark.parametrize(
    ("count", "noun", "expected"),
    [
        (0, ("draft",), "0 drafts"),
        (1, ("draft",), "1 draft"),
        (2, ("draft",), "2 drafts"),
        (1, ("watch", "watches"), "1 watch"),  # a plural that is not an s
        (3, ("watch", "watches"), "3 watches"),
    ],
)
def test_a_count_takes_its_noun_singular_only_for_one(
    count: int, noun: tuple[str, ...], expected: str
) -> None:
    assert counted(count, *noun) == expected


@pytest.mark.parametrize(
    ("target", "lands"),
    [
        ("/notes", "/notes"),
        (
            "/overseer/components/worker?view=map",
            "/overseer/components/worker?view=map",
        ),
        ("//evil.example", "/home"),
        ("/\\evil.example", "/home"),  # browsers read a backslash as a slash
        ("/notes\\..\\elsewhere", "/notes/../elsewhere"),  # still this site
        ("/\t/evil.example", "/home"),  # browsers drop tabs and newlines: //evil
        ("/\n/evil.example", "/home"),
        ("/\x00/evil.example", "/home"),
        ("https://evil.example", "/home"),
        ("javascript:alert(1)", "/home"),
        ("", "/home"),
        (None, "/home"),
    ],
)
def test_only_a_path_on_this_site_is_local(target: str | None, lands: str) -> None:
    """What a ``next`` or a redirect may send someone to: a path here, never
    an address that leaves the site, however it is spelled. A backslash is
    read the way a browser reads it, as a slash."""
    assert site_path(target, "/home") == lands
    assert is_local_path(target) is (lands == target)
