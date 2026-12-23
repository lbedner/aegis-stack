"""What the tracker holds, as figures (``app.core.aggregates``): items open
and closed by source and by milestone, pull requests left out."""

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import ranges
from app.core.aggregates import Aggregate
from app.core.figures import FIGURES
from app.services.tracker.service import item_counts


class Items(BaseModel):
    """Items opened in the window, by where they are and what they are in."""

    model_config = FIGURES

    by_source: dict[str, dict[str, int]]
    open_by_milestone: dict[str, int]
    closed_by_milestone: dict[str, int]


async def items(session: AsyncSession, days: int | None) -> Items:
    by_source: dict[str, dict[str, int]] = {}
    by_milestone: dict[str, dict[str, int]] = {"open": {}, "closed": {}}
    for place, key, title, state, n in await item_counts(session, ranges.start(days)):
        counts = by_source.setdefault(place, {})
        counts[state] = counts.get(state, 0) + n
        if key is not None:
            name = f"{place} {key} {title or ''}".strip()
            by_milestone[state][name] = by_milestone[state].get(name, 0) + n
    return Items(
        by_source=by_source,
        open_by_milestone=by_milestone["open"],
        closed_by_milestone=by_milestone["closed"],
    )


AGGREGATES = (Aggregate("items", "Items open and closed by milestone", items),)
