"""Changes to tracked work, as proposals on the change queue: a new item, an
item moved to another milestone, a milestone edited, a comment.

They are made where the work is tracked, by the source's provider
(``Provider.send``), never kept here instead. Nothing is sent until an admin
approves the card, and the card shows all of it: no text is cut short. A card
is drawn from what was last synced, so showing one costs the provider nothing.
"""

from collections.abc import Sequence

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.figures import FIGURES
from app.core.log import logger
from app.core.time import short_date
from app.services.change_queue.registry import ChangeExecutor, register
from app.services.change_queue.schemas import ChangeDisplayRow
from app.services.tracker import queries
from app.services.tracker.adapters.base import SourceNameError
from app.services.tracker.adapters.registry import provider_for
from app.services.tracker.domains.sync import keep
from app.services.tracker.models import (
    Change,
    MilestoneEdit,
    MoveItem,
    NewComment,
    NewItem,
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)

NEW_ITEM = "tracker.create_item"
MOVE_ITEM = "tracker.move_item"
EDIT_MILESTONE = "tracker.update_milestone"
COMMENT = "tracker.comment"


class Made(BaseModel):
    """A change made, and where: the card's ``note`` once it is decided."""

    model_config = FIGURES

    note: str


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
            f"#{n[1]} {titles.get(n, '(not synced here)')}" if n else None
            for n in named
        ]

    items = await called(TrackerItem, "item")
    milestones = await called(TrackerMilestone, "milestone")
    cards = []
    for change, source, item, milestone in zip(
        changes, sources, items, milestones, strict=True
    ):
        subject, *lines = _rows(change, item, milestone)
        rows = [subject, ("In", source.location), *lines, ("Why", change.why)]
        cards.append([ChangeDisplayRow(label=k, value=v) for k, v in rows if v])
    return cards


async def _check(db: AsyncSession, changes: list[Change]) -> None:
    """Each source as it is kept, and a change to one that is not refused
    when proposed, never a card nobody can approve."""
    known = await queries.every_source(db)
    for change in changes:
        change.source = source_called(known, change.source).location


async def _execute(db: AsyncSession, change: Change, owner_user_id: int | None) -> Made:
    """Send it, then keep what it left. A refusal says why on the card, which
    stays waiting."""
    # ponytail: on SQLite the session holds the write lock while the provider
    # answers (its timeout at most); send from a job if approvals ever crowd.
    source = source_called(await queries.every_source(db), change.source)
    sent = await provider_for(source.provider).send(source, change)
    try:
        async with db.begin_nested():
            await keep(db, source.id or 0, sent)
    except SQLAlchemyError:
        # Made there whatever happens here: failing the card would have it
        # approved, and made, twice. The next sync brings it.
        logger.exception("A change made could not be kept", source=source.location)
    return Made(note=f"Made: {sent.url or source.location}")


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
