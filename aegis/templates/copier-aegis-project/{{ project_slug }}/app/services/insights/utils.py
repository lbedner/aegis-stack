"""Shared helpers for the insights service."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import re

from app.core import ranges


def day_start(day: date | None) -> datetime | None:
    """Midnight opening ``day``; None passes through as "no bound"."""
    return None if day is None else datetime.combine(day, datetime.min.time())


def day_end(day: date | None) -> datetime | None:
    """The last instant of ``day``; None passes through as "no bound"."""
    return None if day is None else datetime.combine(day, datetime.max.time())


def today() -> datetime:
    """Today at midnight, local and naive: the day key the collectors and
    the dashboard windows agree on."""
    return datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)


def range_cutoffs(days: int) -> tuple[datetime, datetime]:
    """(cutoff, prev_cutoff) for a trailing window: ``cutoff`` opens the
    current period, ``prev_cutoff`` the equal-length period before it.
    ``days >= ranges.ALL`` means all time."""
    now = today()
    if days >= ranges.ALL:
        return datetime(2000, 1, 1), datetime(2000, 1, 1)
    cutoff = now - timedelta(days=days)
    return cutoff, cutoff - timedelta(days=days)


def recorded(description: str) -> int:
    """The record a milestone tells of (``5,292 (GitHub 14-Day Clones)``): its
    largest figure before the label, which has figures of its own."""
    said = description.partition("(")[0]
    return max((int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", said)), default=0)
