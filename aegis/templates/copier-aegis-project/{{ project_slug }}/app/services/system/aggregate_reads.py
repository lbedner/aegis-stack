"""The ``aggregate`` tool: what each part of the app holds, as figures
(``app.core.aggregates``), and the lines naming them in an agent's map of
the app (``listed``), since an agent reads what its map names. The
figures are an operator's: the tool, and the map's lines, an admin's."""

from functools import reduce
from operator import or_

from pydantic import BaseModel

from app.core import aggregates, ranges
from app.core.figures import FIGURES, shape_of
from app.core.tools import register_tool


class Named(BaseModel):
    """An aggregate there is, the question it answers, and the figures it
    returns (``figures.shape_of``)."""

    model_config = FIGURES

    name: str
    about: str
    figures: str


class Listed(BaseModel):
    """The aggregates there are, and the windows ``days`` takes."""

    model_config = FIGURES

    aggregates: list[Named]
    windows: list[int]


def _declared() -> list[tuple[str, aggregates.Aggregate]]:
    return sorted(aggregates.declared().items())


def _named() -> list[Named]:
    return [
        Named(name=key, about=one.about, figures=shape_of(one.figures))
        for key, one in _declared()
    ]


def listed() -> str:
    """The aggregates there are, as an agent's map names them, each with
    the figures it returns, so a script reads them without a run to find
    their keys; empty where there are none."""
    names = [f"- {one.name}: {one.about} {one.figures}" for one in _named()]
    if not names:
        return ""
    days = ", ".join(map(str, ranges.DAYS))
    head = (
        f"Aggregates (the aggregate tool reads each; days {days} or all; "
        "each with the figures it returns):"
    )
    return "\n".join([head, *names])


# What the tool returns, as a script is shown it: every aggregate's own
# figures. Typed ``BaseModel`` it was shown an empty shape, and printed each
# answer to look (2026-12-19). Read once, at import: an ``aggregates.py``
# that cannot be read fails here, for every tool, not at its first call.
_Figures = reduce(or_, (one.figures for _, one in _declared()), Listed)


async def aggregate(name: str | None = None, days: int | None = None) -> _Figures:  # type: ignore[valid-type]
    """What each part of the app holds, as figures: counts and sums grouped
    by label, never a row. No ``name``: the aggregates there are
    (``<part>.<name>``), the question each answers, the figures each
    returns, and the windows ``days`` takes (none: all of it). A ``name``
    (``scheduler.runs``): its figures over the last ``days``. Sort, join or
    chart them in the script; only the answer need reach the model."""
    if name is None:
        return Listed(
            aggregates=_named(),
            windows=list(ranges.DAYS),
        )
    return await aggregates.read(name, days)


if _declared():
    aggregate.__doc__ = "{}\n\n    Each name's figures, by type: {}.".format(
        aggregate.__doc__,
        ", ".join(f"{name}: {one.figures.__name__}" for name, one in _declared()),
    )

register_tool(
    "aggregate",
    aggregate,
    description="What each part holds: counts and sums by label, never rows",
    effect="read",
    doing="Counting what each part holds",
    admin=True,
)
