"""The tracker's tools: the one an agent answers about the project's work
with, where what is asked picks the answer, and the one it proposes a change
with. Admin only, as the tracker is."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.core.figures import FIGURES, absent
from app.core.tools import Refused, register_tool
from app.services.system import cuts
from app.services.tracker.service import (
    MOST_ITEMS,
    BugWeeks,
    SourceNameError,
    State,
    TrackerItem,
    TrackerMilestone,
    TrackerService,
    bug_weeks,
    item_counts,
    source_called,
)

# The most items one answer lists.
SHOWN = cuts.MAX_NODES
CUT = "shown, the last changed first: narrow by `label`, `assignee` or `text`."


class SourceBrief(BaseModel):
    model_config = FIGURES

    location: str
    synced_at: datetime | None
    error: str | None = absent()


class MilestoneBrief(BaseModel):
    """A milestone and how far along it is, pull requests left out."""

    model_config = FIGURES

    number: str
    title: str
    source: str
    open: int
    closed: int
    due_on: date | None = absent()


class ItemBrief(BaseModel):
    model_config = FIGURES

    number: str
    title: str
    source: str
    state: str
    labels: list[str] | None = absent()
    assignees: list[str] | None = absent()
    milestone: str | None = absent()
    url: str | None = absent()
    body: str | None = absent()


class Standing(BaseModel):
    """Where the work stands: the open milestones and the bugs."""

    model_config = FIGURES

    sources: list[SourceBrief]
    milestones: list[MilestoneBrief]
    bugs: BugWeeks


class MilestoneRead(BaseModel):
    model_config = FIGURES

    milestone: MilestoneBrief
    items: list[ItemBrief]
    note: str | None = absent()


class ItemsFound(BaseModel):
    model_config = FIGURES

    items: list[ItemBrief]
    note: str | None = absent()


async def _milestones(
    session: AsyncSession, found: list[TrackerMilestone], places: dict[int, str]
) -> list[MilestoneBrief]:
    """``found``, each counted from the items kept, as its lists are."""
    counted = {
        (place, key, state): n for place, key, _, state, n in await item_counts(session)
    }
    return [
        MilestoneBrief(
            number=m.key,
            title=m.title,
            source=places[m.source_id],
            open=counted.get((places[m.source_id], m.key, "open"), 0),
            closed=counted.get((places[m.source_id], m.key, "closed"), 0),
            due_on=m.due_on,
        )
        for m in found
    ]


def _named(
    every: list[TrackerMilestone], asked: str, places: dict[int, str]
) -> TrackerMilestone | Refused:
    """The one milestone ``asked`` means, by number or words of its name, an
    open one before a closed one; more than one is asked back."""
    words = asked.strip().lower()
    matches = [m for m in every if m.key == words] or [
        m for m in every if words and words in m.title.lower()
    ]
    matches = [m for m in matches if m.state == "open"] or matches
    if len(matches) == 1:
        return matches[0]
    said = ", ".join(
        f"{m.key} {m.title} ({places[m.source_id]})" for m in matches or every
    )
    return Refused(
        error=f"Which one? {said}" if matches else f"No milestone {asked}: {said}"
    )


def _item(found: TrackerItem, places: dict[int, str], body: bool) -> ItemBrief:
    return ItemBrief(
        number=found.key,
        title=found.title,
        source=places[found.source_id],
        state=found.state,
        labels=found.labels or None,
        assignees=found.assignees or None,
        milestone=found.milestone_key,
        url=found.url,
        body=found.body if body else None,
    )


async def tracker(
    milestone: str | None = None,
    number: int | None = None,
    state: State | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    source: str | None = None,
) -> Standing | MilestoneRead | ItemsFound | Refused:
    """The project's issues and milestones, as last synced. One call per
    question; ask by argument:

    - Nothing: where things stand. Every open milestone with its open and
      closed counts and due date, the bugs open now and a week ago with
      those opened and closed in each of the last 8 weeks, and when each
      source was last read. "How are we doing?", "are the bugs going up?",
      "which milestones are open?"
    - ``milestone``, its number or words of its name (``milestone="82"``,
      ``milestone="meetings"``): its counts and its open items by name.
      "What's left in milestone 82?" With ``state="closed"``, what is done.
    - ``number``: one issue with its body, open or not. "What is 1920 about?"
    - ``label``, ``assignee``, ``text`` (in a title or body), ``state``, any
      together: the items, last changed first. "Open bugs"
      (``label="bug", state="open"``), "what is Ada on?"
      (``assignee="ada", state="open"``).

    ``source`` (``owner/repo``) narrows any of them to one place. Pull
    requests are left out."""
    async with get_async_session() as session:
        service = TrackerService(session)
        sources = await service.sources()
        places = {s.id: s.location for s in sources if s.id is not None}
        only = None
        if source is not None:
            try:
                only = source_called(sources, source).id
            except SourceNameError as exc:
                return Refused(error=str(exc))
        if number is not None:
            milestone = state = None
        asked = (milestone, number, label, assignee, text, state)
        if all(a is None for a in asked):
            open_ones = await service.milestones(only, "open")
            return Standing(
                sources=[
                    SourceBrief(
                        location=s.location, synced_at=s.synced_at, error=s.error
                    )
                    for s in sources
                    if only in (None, s.id)
                ],
                milestones=await _milestones(session, open_ones, places),
                bugs=await bug_weeks(session, only),
            )
        brief = None
        key = None
        if milestone is not None:
            named = _named(await service.milestones(only), milestone, places)
            if isinstance(named, Refused):
                return named
            (brief,) = await _milestones(session, [named], places)
            only, key = named.source_id, named.key
            # What is left, unless asked for another.
            state = state or "open"
        found = await service.items(
            source_id=only,
            state=state,
            milestone=key,
            number=number,
            label=label,
            assignee=assignee,
            text=text,
            limit=MOST_ITEMS,
        )
        if number is not None and not found:
            return Refused(error=f"No issue {number} here")
        # Nothing found is an answer only for a label that some item has.
        if (
            label is not None
            and not found
            and not await service.items(source_id=only, label=label, limit=1)
        ):
            there = ", ".join(await service.labels(only)) or "no item has one"
            return Refused(error=f"No label {label}: {there}")
        total = len(found)
        if total == MOST_ITEMS:
            total = await service.count_items(
                source_id=only,
                state=state,
                milestone=key,
                number=number,
                label=label,
                assignee=assignee,
                text=text,
            )
    items = [_item(i, places, body=number is not None) for i in found[:SHOWN]]
    note = cuts.cut(None, total, SHOWN, CUT)
    if brief is not None:
        return MilestoneRead(milestone=brief, items=items, note=note)
    return ItemsFound(items=items, note=note)


# The tracker's change types, without its name (``tracker.<verb>``).
Verb = Literal[
    "create_item",
    "move_item",
    "close_item",
    "comment",
    "create_milestone",
    "update_milestone",
]


async def tracker_change(
    verb: Verb,
    source: str,
    item: str | None = None,
    milestone: str | None = None,
    new_milestone: str | None = None,
    title: str | None = None,
    body: str | None = None,
    description: str | None = None,
    due_on: date | Literal[""] | None = None,
    why: str | None = None,
) -> BaseModel:
    """Propose one change to the project's work, made where it is tracked (an
    issue on GitHub) once the user approves its card. Until then nothing has
    changed: say it is ready to approve, never that it is done.

    - ``create_item``: ``title``, and ``body`` (Markdown) and ``milestone``
      where they are known. Look first (``tracker(text=...)``): one that is
      there already gets a comment, not a twin. Under a milestone you are
      proposing too, give its title as ``new_milestone``.
    - ``move_item``: ``item`` to ``milestone``; none given takes it out of
      its milestone.
    - ``close_item``: ``item``, once its work is done.
    - ``create_milestone``: ``title``, and ``description`` and ``due_on``
      where they are known: an epic, with its items under it.
    - ``update_milestone``: ``milestone``, and what changes of its ``title``,
      ``description`` and ``due_on`` ("" for none of the last two).
    - ``comment``: ``item`` and ``body``.

    ``source`` is ``owner/repo``; ``item`` and ``milestone`` are numbers, both
    as ``tracker`` gives them. ``why`` is one line for the card, never sent."""
    from app.services.change_queue import tools as queue_tools

    given = {
        "source": source,
        "item": item,
        "milestone": milestone,
        "new_milestone": new_milestone,
        "title": title,
        "body": body,
        "description": description,
        "due_on": due_on,
        "why": why,
    }
    payload = {field: value for field, value in given.items() if value is not None}
    if verb == "move_item":  # said, though it is none: out of any
        payload.setdefault("milestone", None)
    return await queue_tools.propose(f"tracker.{verb}", payload)


register_tool(
    "tracker", tracker, effect="read", admin=True, doing="Reading the tracker"
)
register_tool(
    "tracker_change",
    tracker_change,
    effect="proposes",
    cards=True,
    admin=True,
    doing="Proposing a change to the tracker",
)
