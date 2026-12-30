"""What a card for tracked work is about, read off its stored payload: for who
proposes changes to tell one that is there already, waiting or turned down,
without knowing a payload's fields or how an item is named."""

from typing import Any

from app.services.change_queue.models import PendingChange
from app.services.tracker.domains.changes import NEW_ITEM, NEW_MILESTONE

# A change by what it would do and where: its type, its source, and the title
# (lower) or the number it is about.
About = tuple[str, str, str]


def item_ref(source: str, key: str) -> str:
    """An item's name across every source, whichever system tracks it."""
    return f"{source}#{key}"


def about(change_type: str, payload: dict[str, Any]) -> About:
    what = payload.get("item") or payload.get("title")
    return change_type, payload["source"], str(what or "").lower()


def item_of(row: PendingChange) -> str | None:
    """The item a card is about (``item_ref``): the one it opened, once it is
    approved, or the one it changes."""
    opened = row.change_type == NEW_ITEM
    key = (row.result or {}).get("key") if opened else row.payload.get("item")
    return item_ref(row.payload["source"], key) if key else None


def milestone_awaited(row: PendingChange) -> About | None:
    """What the card of the new milestone an item goes in is ``about``."""
    title = row.payload.get("new_milestone")
    named = {"source": row.payload["source"], "title": title}
    return about(NEW_MILESTONE, named) if title else None
