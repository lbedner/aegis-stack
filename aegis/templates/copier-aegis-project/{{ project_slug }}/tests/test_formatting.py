"""How figures, times and names read (``app.core.formatting``), for the CLI
and both dashboards."""

from collections.abc import Callable
from datetime import UTC, date, datetime, tzinfo
from typing import Self

import pytest

from app.core.formatting import (
    counted,
    first_sentence,
    format_ago,
    format_bytes,
    format_clock,
    format_date,
    format_duration_ms,
    format_minutes,
    format_next_run_time,
    format_relative_time,
    format_schedule_human_readable,
    format_span,
    format_timestamp,
    format_value,
    is_local_path,
    page_number,
    safe_filename,
    site_path,
    slugify,
    split_matches,
    spoken_key,
    with_query,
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
            ("2026-05-18T12:00:01+00:00", "23 hours ago"),
            ("2026-05-18T12:00:00+00:00", "May 18 12:00"),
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
            ("2026-04-20T12:00:00+00:00", "29 days ago"),
            ("2026-04-19T12:00:00+00:00", "1 month ago"),
            ("2025-11-19T12:00:00+00:00", "6 months ago"),
            ("2025-05-20T12:00:00+00:00", "12 months ago"),
            ("2025-05-19T12:00:00+00:00", "1 year ago"),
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


class _AtNow(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> Self:
        return cls.fromtimestamp(NOW.timestamp(), tz)


@pytest.mark.parametrize(
    ("at", "reads"),
    [
        ("2026-05-19T11:59:59Z", "Past due"),
        ("2026-05-19T12:00:00Z", "in 0s"),
        ("2026-05-19T12:00:59Z", "in 59s"),
        ("2026-05-19T12:01:00Z", "in 1m"),
        ("2026-05-19T12:59:59Z", "in 59m"),
        ("2026-05-19T13:00:00Z", "in 1.0h"),
        ("2026-05-19T14:00:00Z", "in 2h"),
        ("2026-05-20T11:59:59Z", "in 23h"),
        ("2026-05-20T12:00:00Z", "in 1d"),
        ("2026-05-22T11:59:00Z", "in 2d"),
        ("2026-05-19T17:00:00+02:00", "in 3h"),
        ("2026-05-19T10:00:00-05:00", "in 3h"),
        ("2026-05-19T15:00:00", "in 3h"),  # no offset is UTC
        ("2026-05-19T15:00:30", "in 3h"),
        ("", "Unknown"),
        ("soon", "Unknown"),
    ],
)
def test_a_next_run_reads_as_how_far_off_it_is(
    at: str, reads: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("datetime.datetime", _AtNow)

    assert format_next_run_time(at) == reads


@pytest.mark.parametrize(
    ("schedule", "reads"),
    [
        ("Cron: hour=2, minute=0, second=0", "Daily at 02:00 UTC"),
        ("Cron: hour=14, minute=5, second=0", "Daily at 14:05 UTC"),
        ("Cron: day_of_week=mon, hour=9, minute=0", "Mon at 09:00 UTC"),
        ("Cron: day_of_week=mon-fri, hour=2, minute=0", "Mon-Fri at 02:00 UTC"),
        (
            "Cron: day_of_week=0, hour=9, minute=0",
            "Cron: day_of_week=0, hour=9, minute=0",
        ),
        ("Cron: day=1, hour=9, minute=0", "Cron: day=1, hour=9, minute=0"),
        ("Cron: hour=*/6, minute=0, second=0", "Cron: hour=*/6, minute=0, second=0"),
        ("Every 5m", "Every 5m"),
        ("Unknown", "Unknown schedule"),
        ("", "Unknown schedule"),
    ],
)
def test_a_schedule_reads_as_its_days_and_time(schedule: str, reads: str) -> None:
    assert format_schedule_human_readable(schedule) == reads
    # In the zone its jobs run in.
    elsewhere = format_schedule_human_readable(schedule, "Asia/Tokyo")
    assert elsewhere == reads.replace("UTC", "Asia/Tokyo")


@pytest.mark.parametrize(
    ("written", "given", "reads"),
    [
        (format_date, "2026-08-19", "Aug 19, 2026"),
        (format_date, "2026-08-19T23:30:00Z", "Aug 19, 2026"),
        (format_date, date(2026, 8, 9), "Aug 9, 2026"),
        (format_date, datetime(2026, 8, 9, 14, 30), "Aug 9, 2026"),
        (format_date, None, ""),
        (format_date, "", ""),
        (format_date, "someday", "someday"),  # shown, not hidden
        (format_timestamp, "2026-08-19T14:05:09", "14:05:09"),
        (format_timestamp, None, "\u2014"),
        (format_timestamp, "someday", "\u2014"),
        (format_duration_ms, 999, "999ms"),
        (format_duration_ms, 999.6, "1.0s"),
        (format_duration_ms, 1000, "1.0s"),
        (format_duration_ms, 59_940, "59.9s"),
        (format_duration_ms, 59_960, "1m 0s"),
        (format_duration_ms, 119_700, "2m 0s"),
        (format_duration_ms, "1240", "1.2s"),
        (format_duration_ms, 60_000, "1m 0s"),
        (format_duration_ms, 225_000, "3m 45s"),
        (format_duration_ms, None, "\u2014"),
        (format_duration_ms, "slow", "\u2014"),
        (format_minutes, 750, "12.5"),
        (format_minutes, 90_000, "1,500.0"),
        (format_minutes, 0, None),
        (format_ago, 90, "1m 30s ago"),
        (format_ago, None, None),
    ],
)
def test_a_date_or_a_length_of_time_reads_plainly(
    written: Callable[[object], str | None], given: object, reads: str | None
) -> None:
    assert written(given) == reads


@pytest.mark.parametrize(
    ("made", "given", "expected"),
    [
        (spoken_key, "  Big\n  AL ", "big al"),
        (slugify, " Stop & Shop, #12! ", "stop-shop-12"),
        (slugify, "\u4e2d\u6587", ""),
        (first_sentence, "\n  One\n  line. Two.\n\nMore.", "One line."),
        (first_sentence, "Uses app.core only", "Uses app.core only"),
        (first_sentence, None, ""),
    ],
)
def test_words_are_put_in_the_form_they_are_matched_or_listed_by(
    made: Callable[[str | None], str], given: str | None, expected: str
) -> None:
    assert made(given) == expected


@pytest.mark.parametrize(
    ("raw", "page"),
    [("3", 3), ("1", 1), ("0", 1), ("-2", 1), ("", 1), (None, 1), ("two", 1)],
)
def test_a_page_asked_for_is_a_page_there_can_be(raw: str | None, page: int) -> None:
    assert page_number(raw) == page


def test_a_link_carries_only_the_filters_that_are_set() -> None:
    assert with_query("/logs", q="a b", level="", kind=None) == "/logs?q=a+b"
    assert with_query("/logs", kind=["x", "", "y"]) == "/logs?kind=x&kind=y"
    assert with_query("/logs", kind=[]) == "/logs"
    # An address that is filtered already: a list with one of its rows open.
    assert with_query("/logs?q=a", row="1-2") == "/logs?q=a&row=1-2"


@pytest.mark.parametrize(
    ("size", "reads"),
    [
        (0, "0 B"),
        (1023, "1023 B"),
        (1024, "1.0 KB"),
        (9_400_000, "9.0 MB"),
        (222_298_112, "212.0 MB"),
        (3 * 1024**3, "3.0 GB"),
        (1024**4, "1.0 TB"),
        (2048 * 1024**4, "2048.0 TB"),
    ],
)
def test_format_bytes_picks_the_unit_that_reads(size: int, reads: str) -> None:
    assert format_bytes(size) == reads


def test_format_span_reads_in_its_two_largest_units() -> None:
    assert format_span(0) == "0s"
    assert format_span(8) == "8s"
    assert format_span(60) == "1m"
    assert format_span(125) == "2m 5s"
    assert format_span(3720) == "1h 2m"
    assert format_span(86400) == "1d"
    assert format_span(90061) == "1d 1h"
    assert format_span(-1) is None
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
    # Rounded before its unit is picked, so none reads "1024.0 KB".
    (1023, "bytes", "1023 B"),
    (1048524, "bytes", "1023.9 KB"),
    (1048575, "bytes", "1.0 MB"),
    (1073741823, "bytes", "1.0 GB"),
    (2048, "bytes_per_second", "2.0 KB/s"),
    (512, "bytes_per_second", "512 B/s"),
    (1.24, "seconds", "1.2 s"),
    (10, "seconds", "10 s"),
    (70.4, "seconds", "70 s"),
    (-1234.5, "money", "-$1,234.50"),
    (0, "money", "$0.00"),
    (1234, None, "1,234"),
    (1234.5, None, "1,234.5"),
]


@pytest.mark.parametrize(("value", "fmt", "expected"), CHART_FORMATS)
def test_a_charted_value_reads_in_its_charts_format(
    value: float, fmt: str | None, expected: str
) -> None:
    assert format_value(value, fmt) == expected


# A search's matches, for split_matches and its browser twin (app.js
# splitMatches, the client-side filter: tests/web/test_app_js_rows.py).
MATCH_CASES = [
    (
        "Write failed, write again",
        "WRITE",
        [("Write", True), (" failed, ", False), ("write", True), (" again", False)],
    ),
    ("Write failed", "", [("Write failed", False)]),
    ("Write failed", "nothing", [("Write failed", False)]),
    ("", "write", [("", False)]),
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
