"""One clock for every service.

Timestamp columns across the app are naive UTC: SQLite has no timezone
type and asyncpg rejects aware datetimes against ``timestamp without
time zone``. Every service used to define this helper under its own
name; this is the one they share.
"""

from __future__ import annotations

import calendar
from datetime import UTC, date, datetime
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utcnow() -> datetime:
    """Now, in UTC, as the naive datetime the timestamp columns store."""
    return datetime.now(UTC).replace(tzinfo=None)


def clock_gap() -> float:
    """The time of day less the monotonic clock, in seconds. Asleep, the
    computer stops the second alone: the gap grows by how long it slept.
    Never the running loop's clock: uvloop's goes on in sleep on macOS."""
    return time.time() - time.monotonic()


def today() -> date:
    """Today's date on the same clock: UTC, never the host's local date,
    which runs a day apart from it for part of every evening."""
    return utcnow().date()


def as_stored(value: datetime) -> datetime:
    """A datetime as the timestamp columns store it: naive UTC.

    ``utcnow()``'s counterpart for a value that already exists. An aware
    value is converted to UTC first, so the stored instant is the right one;
    a naive value is taken to be UTC already, the storage convention.
    """
    if value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def zone_named(name: str | None) -> ZoneInfo | None:
    """The time zone called ``name`` (``America/New_York``); None when
    there is no such zone."""
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError):
        return None


def as_local(stored: datetime, zone: ZoneInfo) -> datetime:
    """A stored time (naive UTC, ``as_stored``) in ``zone``."""
    return stored.replace(tzinfo=UTC).astimezone(zone)


# Monday-first weeks, the ISO week the rest of the app reasons in.
WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WEEKS = calendar.Calendar(firstweekday=0)


def month_grid(year: int, month: int) -> list[list[date]]:
    """Weeks of seven dates covering ``year``/``month``.

    Leading and trailing cells belong to the neighbouring months, so every
    week is a full row and a calendar never changes shape mid-month.
    """
    return [list(week) for week in _WEEKS.monthdatescalendar(year, month)]


def month_days(day: date) -> tuple[date, date]:
    """The first and last day a calendar of ``day``'s month shows."""
    weeks = month_grid(day.year, day.month)
    return weeks[0][0], weeks[-1][-1]


def shift_month(anchor: date, delta: int) -> date:
    """``anchor`` moved ``delta`` months, clamped to the 1st.

    Anchored to day 1 on purpose: stepping from 31 Jan would otherwise
    have to invent a 31 Feb, and every strategy for that (clamp, skip,
    overflow) surprises someone.
    """
    index = (anchor.year * 12 + anchor.month - 1) + delta
    return date(index // 12, index % 12 + 1, 1)


# ``short_date``'s own ``today`` argument shadows the function.
_today = today


def short_date(value: date | datetime | str | None, today: date | None = None) -> str:
    """``Jul 15`` this year, ``Jul 15, 2025`` otherwise; a ``YYYY-MM`` month
    is ``Jul`` / ``Jul 2025``. Blank stays blank."""
    if not value:
        return ""
    if isinstance(value, str) and len(value) == 7:
        try:
            month = datetime.strptime(value, "%Y-%m").date()
        except ValueError:
            return value
        this_year = month.year == (today or _today()).year
        return f"{month:%b}" if this_year else f"{month:%b %Y}"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if isinstance(value, datetime):
        value = value.date()
    label = f"{value:%b} {value.day}"
    if value.year == (today or _today()).year:
        return label
    return f"{label}, {value.year}"
