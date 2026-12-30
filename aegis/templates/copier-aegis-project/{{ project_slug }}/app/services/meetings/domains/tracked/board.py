"""What is there before a meeting is sorted: the epics and the open items, the
cards that wait and those turned down, and the items meetings opened that
have gone quiet. It is what the model is shown, and what its answer is held
to, so nothing is proposed twice whatever it says."""

from dataclasses import dataclass

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services import change_queue
from app.services.change_queue import PendingChange
from app.services.meetings.domains.series.queries import meetings_on, series_link
from app.services.meetings.domains.tracked import queries
from app.services.meetings.domains.tracked.queries import QUIET_AFTER
from app.services.meetings.models import Meeting
from app.services.tracker.service import (
    NEW_ITEM,
    NEW_MILESTONE,
    TrackerItem,
    TrackerMilestone,
    TrackerService,
    item_of,
    item_ref,
)

# How far back in its series an item gone quiet is looked for.
SERIES = 50
# The most items, and cards turned down, a model is shown: the latest of
# each. What it answers is held to all of them.
MOST_SHOWN = 500
MOST_TURNED_DOWN = 100


@dataclass(frozen=True)
class Board:
    # The name of each place work is tracked, by its id.
    places: dict[int, str]
    # Open or closed, the open ones first.
    epics: list[TrackerMilestone]
    # The open items and those gone quiet (with the lines they came from), by
    # their names, lower.
    items: dict[str, TrackerItem]
    quiet: dict[str, list[int]]
    waiting: list[PendingChange]
    refused: list[PendingChange]
    # What this meeting proposed and was answered, whichever way.
    decided: list[PendingChange]
    # The meetings of its series just before it, the latest first.
    before: list[int]

    def named(self, said: str) -> str:
        """The item a model calls ``said``, as ``items`` has it; the place may
        be left out where there is one."""
        ref = said.strip().lower()
        if ref in self.items or len(self.places) != 1:
            return ref
        return "".join(self.places.values()).lower() + ref

    def place(self, said: str) -> int | None:
        """The place a model calls ``said``, or the only one there is."""
        if len(self.places) == 1:
            return next(iter(self.places))
        called = {name.lower(): place for place, name in self.places.items()}
        return called.get(said.strip().lower())


async def read_board(db: AsyncSession, meeting: Meeting) -> Board:
    """The board as ``meeting`` finds it, without the cards of its own that a
    pass replaces."""
    tracker = TrackerService(db)
    places = {s.id or 0: s.location for s in await tracker.sources()}
    items = {
        item_ref(places[item.source_id], item.key).lower(): item
        for item in await tracker.open_items()
    }
    replaced = {row.id for row in await queries.replaceable(db, meeting.id or 0)}
    own = [row for _, row in await queries.changes_of(db, [meeting.id or 0])]

    async def cards(status: str) -> list[PendingChange]:
        return await change_queue.list_changes(
            db, owner_user_id=None, status=status, service="tracker"
        )

    link = series_link(meeting.url)
    met = [
        m.id or 0
        for m in await meetings_on(db, meeting.owner_user_id, link)
        if m.id != meeting.id and m.created_at <= meeting.created_at
    ][:SERIES]
    before, earlier = met[: QUIET_AFTER - 1], met[QUIET_AFTER - 1 :]
    return Board(
        places=places,
        epics=sorted(
            await tracker.milestones(), key=lambda m: m.state == "open", reverse=True
        ),
        items=items,
        quiet=await _quiet(db, meeting.id or 0, before, earlier, set(items)),
        waiting=[row for row in await cards("pending") if row.id not in replaced],
        # ponytail: every card ever turned down is read, withdrawn ones too;
        # keep the outcome in a column of its own if they come to thousands.
        refused=[row for row in await cards("rejected") if _turned_down(row)],
        decided=[r for r in own if r.status == "approved" or _turned_down(r)],
        before=before,
    )


def _turned_down(row: PendingChange) -> bool:
    """Refused by a person, not taken back by whoever proposed it."""
    return change_queue.outcome_of(row) == "rejected"


async def _quiet(
    db: AsyncSession,
    meeting_id: int,
    before: list[int],
    earlier: list[int],
    there: set[str],
) -> dict[str, list[int]]:
    """The items still ``there`` that an ``earlier`` meeting opened, that no
    card of this one or those just ``before`` was about, and that have not
    been asked about: once is enough."""
    if not earlier:
        return {}
    opened: dict[str, int] = {}
    spoken_of: set[str] = set()
    for link, row in await queries.changes_of(db, [meeting_id, *before, *earlier]):
        # What was taken back, or is about to be, was never said.
        own = link.meeting_id == meeting_id and row.status == "pending"
        ref = item_of(row)
        if ref is None or own or change_queue.outcome_of(row) == "withdrawn":
            continue
        if link.quiet or link.meeting_id not in earlier:
            spoken_of.add(ref.lower())
        elif row.change_type == NEW_ITEM:
            opened[ref.lower()] = link.change_id
    quiet = {r: c for r, c in opened.items() if r in there and r not in spoken_of}
    lines = await queries.lines_of(db, list(quiet.values()))
    return {ref: lines[change] for ref, change in quiet.items() if change in lines}


def shown(board: Board) -> str:
    """The board as the model reads it."""
    epics = {(e.source_id, e.key): e.title for e in board.epics}
    said = ["Where work is tracked, with its open epics:"]
    for place, name in board.places.items():
        said += [name]
        said += [
            f"- {epic.title}"
            for epic in board.epics
            if epic.source_id == place and epic.state == "open"
        ]

    def called(ref: str) -> str:
        item = board.items[ref]
        epic = epics.get((item.source_id, item.milestone_key or ""))
        name = item_ref(board.places[item.source_id], item.key)
        return f"- {name} {item.title}" + (f" (epic: {epic})" if epic else "")

    parts = {
        "Open items:": [called(ref) for ref in list(board.items)[:MOST_SHOWN]],
        "Waiting for an answer:": _titles(board.waiting),
        "Turned down:": _titles(board.refused)[:MOST_TURNED_DOWN],
        "Items gone quiet:": [called(ref) for ref in board.quiet],
    }
    for heading, lines in parts.items():
        if lines:
            said += ["", heading, *lines]
    return "\n".join(said)


def _titles(rows: list[PendingChange]) -> list[str]:
    kinds = {NEW_MILESTONE: "epic", NEW_ITEM: "item"}
    return [
        f"- {row.payload['source']} {kinds[row.change_type]}: {row.payload['title']}"
        for row in rows
        if row.change_type in kinds
    ]
