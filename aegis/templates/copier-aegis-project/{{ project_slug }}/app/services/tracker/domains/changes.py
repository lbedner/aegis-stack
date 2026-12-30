"""Changes to tracked work, as proposals on the change queue: a new item, an
item moved to another milestone, commented on or closed, a milestone made or
edited.

They are made where the work is tracked, by the source's provider
(``Provider.send``), never kept here instead. Nothing is sent until an admin
approves the card, and the card shows all of it: no text is cut short. A card
is drawn from what was last synced, so showing one costs the provider nothing.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.figures import FIGURES, absent
from app.core.log import logger
from app.core.time import short_date
from app.services.change_queue.cards import outcome_of
from app.services.change_queue.queries import list_changes
from app.services.change_queue.registry import ChangeExecutor, register
from app.services.change_queue.schemas import ChangeDisplayRow
from app.services.tracker import queries
from app.services.tracker.adapters.base import SourceNameError
from app.services.tracker.adapters.registry import provider_for
from app.services.tracker.domains.sync import keep
from app.services.tracker.models import (
    Change,
    CloseItem,
    MilestoneEdit,
    MoveItem,
    NewComment,
    NewItem,
    NewMilestone,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)

NEW_ITEM = "tracker.create_item"
MOVE_ITEM = "tracker.move_item"
CLOSE_ITEM = "tracker.close_item"
NEW_MILESTONE = "tracker.create_milestone"
EDIT_MILESTONE = "tracker.update_milestone"
COMMENT = "tracker.comment"


class Made(BaseModel):
    """A change made, and where: the card's ``note`` once it is decided, and
    the ``key`` of the item or milestone it left."""

    model_config = FIGURES

    note: str
    key: str | None = absent()


def source_called(sources: Sequence[TrackerSource], name: str) -> TrackerSource:
    """The source at ``name``, whatever its case; ``SourceNameError`` names
    those there are."""
    where = name.strip().lower()
    for source in sources:
        if source.location.lower() == where:
            return source
    known = ", ".join(source.location for source in sources) or "none yet"
    raise SourceNameError(f"No source {name}: {known}")


def _rows(
    change: Change, item: str | None, milestone: str | None
) -> list[tuple[str, str | None]]:
    """What a card says of ``change``; a line with no value is left out."""
    match change:
        case NewItem():
            return [
                ("Title", change.title),
                ("Milestone", milestone),
                ("Text", change.body or None),
            ]
        case MoveItem():
            return [("Item", item), ("To", milestone or "None: out of its milestone")]
        case CloseItem():
            return [("Item", item)]
        case NewMilestone():
            return [
                ("Title", change.title),
                ("Due", change.due_on and short_date(change.due_on)),
                ("Description", change.description or None),
            ]
        case MilestoneEdit():
            return [
                ("Milestone", milestone),
                ("New title", change.title),
                ("New description", _edited(change.description)),
                ("New due date", _edited(change.due_on and short_date(change.due_on))),
            ]
        case NewComment():
            return [("Item", item), ("Comment", change.body)]
    raise TypeError(type(change).__name__)


def _edited(value: str | None) -> str | None:
    """Emptied is an edit; left alone (None) is not."""
    return "None" if value == "" else value


def _named(key: str, title: str) -> str:
    return f"#{key} {title}"


async def _describe(
    db: AsyncSession, changes: list[Change], owner_user_id: int | None
) -> list[list[ChangeDisplayRow]]:
    known = await queries.every_source(db)
    sources = [source_called(known, change.source) for change in changes]

    async def called(
        model: type[TrackerItem | TrackerMilestone], field: str
    ) -> list[str | None]:
        """What each change calls its ``field``, as last synced."""
        named = [
            (source.id or 0, key) if (key := getattr(change, field, None)) else None
            for change, source in zip(changes, sources, strict=True)
        ]
        titles = await queries.titles(db, model, {n for n in named if n})
        return [
            _named(n[1], titles.get(n, "(not synced here)")) if n else None
            for n in named
        ]

    items = await called(TrackerItem, "item")
    milestones = await called(TrackerMilestone, "milestone")
    promised = await _promised(db, changes, sources)
    for index, change in enumerate(changes):
        if name := _promise(change):
            milestones[index] = _so_far(change, promised.get(name))
    cards = []
    for change, source, item, milestone in zip(
        changes, sources, items, milestones, strict=True
    ):
        subject, *lines = _rows(change, item, milestone)
        rows = [subject, ("In", source.location), *lines, ("Why", change.why)]
        cards.append([ChangeDisplayRow(label=k, value=v) for k, v in rows if v])
    return cards


@dataclass(frozen=True)
class _Promised:
    """The new milestone an item was proposed with, by what became of its
    card: made (its ``key``), still waiting, or turned down (neither)."""

    title: str
    key: str | None = None
    waits: bool = False

    @property
    def turned_down(self) -> bool:
        return self.key is None and not self.waits


# A milestone by its source and title, both lower.
_Name = tuple[str, str]


def _promise(change: Change) -> _Name | None:
    """The new milestone ``change`` goes in, if it names one."""
    title = change.new_milestone if isinstance(change, NewItem) else None
    return (change.source.lower(), title.lower()) if title else None


async def _promised(
    db: AsyncSession, changes: Sequence[Change], sources: Sequence[TrackerSource]
) -> dict[_Name, _Promised]:
    """The new milestones ``changes`` go in. Each is followed by the card it
    was proposed on, so it is found whatever it is called by now; one with no
    card, by its title. One not here was never proposed, was taken back, or
    is made and not synced yet."""
    if not any(_promise(change) for change in changes):
        return {}
    places = {source.id: source.location.lower() for source in sources}
    # "open" sorts after "closed", so of two by one title the open one stays.
    there = sorted(await queries.milestones(db), key=lambda m: m.state)
    found = {
        (places[m.source_id], m.title.lower()): _Promised(m.title, key=m.key)
        for m in there
        if m.source_id in places
    }
    cards = await list_changes(
        db, owner_user_id=None, status=None, change_type=NEW_MILESTONE
    )
    for card in reversed(cards):  # the latest has the last word
        title = card.payload["title"]
        name = card.payload["source"].lower(), title.lower()
        key = (card.result or {}).get("key")
        match outcome_of(card):
            case "pending":
                found[name] = _Promised(title, waits=True)
            case "approved" if key:  # else it is found by its title, once synced
                found[name] = _Promised(title, key=key)
            case "rejected":
                found.setdefault(name, _Promised(title))
            case _ if name in found and found[name].turned_down:
                del found[name]  # asked again since, and that was no answer
    return found


def _so_far(change: Change, promised: _Promised | None) -> str | None:
    """What a card says of the new milestone ``change`` goes in."""
    title = getattr(change, "new_milestone", None)
    if promised is None:
        return f"{title} (not there)"
    if promised.waits:
        return f"{title} (not made yet)"
    return _named(promised.key, promised.title) if promised.key else None


def _not_there(change: Change, why: str) -> SourceNameError:
    title = getattr(change, "new_milestone", None)
    return SourceNameError(f"No milestone {title} at {change.source}{why}")


async def _in_its_milestone(
    db: AsyncSession, change: Change, source: TrackerSource
) -> Change:
    """``change`` with the number of the milestone it was proposed with, now
    that there is one; in none, where that was turned down."""
    name = _promise(change)
    if name is None:
        return change
    promised = (await _promised(db, [change], [source])).get(name)
    if promised is None:
        raise _not_there(change, ": propose it again, or sync it if it is made")
    if promised.waits:
        raise _not_there(change, " yet: approve its card first")
    return change.model_copy(update={"milestone": promised.key, "new_milestone": None})


async def _check(db: AsyncSession, changes: list[Change]) -> None:
    """Each source as it is kept, and a change to one that is not, or into a
    new milestone nobody proposed, refused when proposed: never a card nobody
    can approve."""
    known = await queries.every_source(db)
    for change in changes:
        change.source = source_called(known, change.source).location
    promised = await _promised(db, changes, known)
    for change in changes:
        if name := _promise(change):
            if name not in promised:
                raise _not_there(change, ": propose it first")
            if promised[name].turned_down:
                raise _not_there(change, ": it was turned down")


async def _execute(db: AsyncSession, change: Change, owner_user_id: int | None) -> Made:
    """Send it, then keep what it left. A refusal says why on the card, which
    stays waiting."""
    # ponytail: on SQLite the session holds the write lock while the provider
    # answers (its timeout at most); send from a job if approvals ever crowd.
    source = source_called(await queries.every_source(db), change.source)
    change = await _in_its_milestone(db, change, source)
    sent = await provider_for(source.provider).send(source, change)
    try:
        async with db.begin_nested():
            await keep(db, source.id or 0, sent)
    except SQLAlchemyError:
        # Made there whatever happens here: failing the card would have it
        # approved, and made, twice. The next sync brings it.
        logger.exception("A change made could not be kept", source=source.location)
    left = next(iter([*sent.items, *sent.milestones]), None)
    return Made(
        note=f"Made: {sent.url or source.location}", key=left.key if left else None
    )


# Each said in full: the twin reads them from the source (``declarations``).
register(
    ChangeExecutor(
        change_type=NEW_ITEM,
        title="New item",
        description="Open an item (an issue, on GitHub) where the work is tracked.",
        payload_model=NewItem,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerItem,
        admin=True,
        outside=True,
    )
)
register(
    ChangeExecutor(
        change_type=MOVE_ITEM,
        title="Move an item",
        description="Put an item in another milestone, or out of any.",
        payload_model=MoveItem,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerItem,
        admin=True,
        outside=True,
    )
)
register(
    ChangeExecutor(
        change_type=CLOSE_ITEM,
        title="Close an item",
        description="Close an item whose work is done.",
        payload_model=CloseItem,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerItem,
        admin=True,
        outside=True,
    )
)
register(
    ChangeExecutor(
        change_type=NEW_MILESTONE,
        title="New milestone",
        description="Open a milestone (an epic) that items go under.",
        payload_model=NewMilestone,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerMilestone,
        admin=True,
        outside=True,
    )
)
register(
    ChangeExecutor(
        change_type=EDIT_MILESTONE,
        title="Edit a milestone",
        description="Change a milestone's title, description or due date.",
        payload_model=MilestoneEdit,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerMilestone,
        admin=True,
        outside=True,
    )
)
register(
    ChangeExecutor(
        change_type=COMMENT,
        title="Comment",
        description="Comment on an item.",
        payload_model=NewComment,
        execute=_execute,
        describe=_describe,
        check=_check,
        object=TrackerItem,
        admin=True,
        outside=True,
    )
)
