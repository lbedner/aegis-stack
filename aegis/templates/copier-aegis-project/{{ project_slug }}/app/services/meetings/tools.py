"""Meetings' tools (``app.core.tools.load_tools``): one read of the
meetings for Overseer's chat or any agent granted it, answering by what it
is asked: the series and the latest meetings, one series, one meeting in
full, or a search of what was said. Read-only. And, in the call she is in
(``live.MEETING``), the pages her tile shows (``meeting_pages``; a steps
page is sent its figures in or out of one) and leaving it
(``leave_meeting``), when asked."""

from typing import Literal

from pydantic import BaseModel, ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.core.figures import FIGURES, absent, misfit
from app.core.formatting import format_clock
from app.core.tools import Refused, current_owner_user_id, register_tool
from app.services.meetings.service import (
    IN_PROGRESS,
    LEAVE_MEETING,
    MEETING,
    PAGE_SECONDS,
    BoardStep,
    Meeting,
    MeetingNotFoundError,
    MeetingPage,
    MeetingSeries,
    MeetingsService,
    PageIn,
    PageNotFoundError,
    PageRefusedError,
    PagesService,
    SeriesNotFoundError,
    SeriesService,
    StepsIn,
    chosen_pages,
    meeting_link,
    note_points,
    page_kind,
    pages_named,
    search_meetings,
    series_name,
    status_label,
)
from app.services.shared.deps import caller_is_admin

# How many hits a search hands over, and how many meetings the list does.
HITS = 20
RECENT = 10


class MeetingHit(BaseModel):
    """One place a search found the words, as the tool hands it over."""

    model_config = FIGURES

    meeting_id: int
    # "Transcript", or the part of the notes ("Summary", "Decisions", ...).
    part: str
    speaker: str | None
    # How far into the call, as a clock reads it ("12:04").
    at: str | None
    text: str
    link: str


async def _search(
    session: AsyncSession, admin: bool, owner: int | None, query: str
) -> list[MeetingHit]:
    hits = await search_meetings(session, owner, query, HITS)
    return [
        MeetingHit(
            meeting_id=hit.meeting_id,
            part=hit.part,
            speaker=hit.speaker,
            at=None if hit.at is None else format_clock(hit.at),
            text=hit.text,
            link=meeting_link(hit.meeting_id, hit.line_id, admin),
        )
        for hit in hits
    ]


class SeriesBrief(BaseModel):
    """One series of meetings: a recurring meeting over time."""

    model_config = FIGURES

    series_id: int
    name: str
    # How many of its meetings it was last read from.
    meetings: int
    # The day it was last written, after its latest meeting (ISO).
    updated: str
    # One sentence: where the series stands now.
    headline: str


class SeriesTheme(BaseModel):
    """Something the series keeps coming back to, and where it stands."""

    model_config = FIGURES

    text: str
    status: str


class SeriesRead(SeriesBrief):
    """A series in full; a part with nothing in it is left out."""

    themes: list[SeriesTheme] | None = absent()
    settled: list[str] | None = absent()
    shifted: list[str] | None = absent()
    still_open: list[str] | None = absent()
    mood: list[str] | None = absent()
    # Its latest meetings, newest first: each one reads in full.
    meeting_ids: list[int]


class MeetingBrief(BaseModel):
    """One meeting the bot was asked into."""

    model_config = FIGURES

    meeting_id: int
    # What its calendar calls it, if any does.
    title: str | None = absent()
    # The day it was asked for (ISO).
    day: str
    status: str
    # Why it ended so, where not by the call ending.
    reason: str | None = absent()
    link: str


class Overview(BaseModel):
    """Every series, latest written first, and the latest meetings."""

    model_config = FIGURES

    series: list[SeriesBrief]
    recent: list[MeetingBrief]


class MeetingNote(BaseModel):
    """One point of a meeting's notes."""

    model_config = FIGURES

    # "Summary", or the part of the notes ("Decisions", "Action items"...).
    part: str
    text: str
    # Whose it is (an action item's owner, a position's speaker).
    who: str | None = absent()
    due: str | None = absent()


class MeetingLine(BaseModel):
    """One line of a meeting, as it was said."""

    model_config = FIGURES

    speaker: str
    at: str
    text: str
    link: str


class MeetingRead(MeetingBrief):
    """A meeting in full: its notes (left out until written), every line."""

    notes: list[MeetingNote] | None = absent()
    lines: list[MeetingLine]


async def meetings(
    query: str | None = None,
    meeting_id: int | None = None,
    series_id: int | None = None,
) -> Overview | MeetingRead | SeriesRead | list[MeetingHit] | Refused:
    """The user's meetings (an admin's: everyone's), read back. Asked
    nothing: every series (a recurring meeting read over time) with its
    headline, and the latest meetings. With ``series_id``: that series in
    full, what it keeps coming back to (each theme open, answered or done),
    what was settled, shifted and is still open, the mood, and its
    meetings. With ``meeting_id``: that meeting in full, its notes and
    every line said, who said it and how far into the call; read it to
    answer anything about one call. With ``query``: the transcript lines
    and notes that have any of its words, those with the most first; use
    it to find which call something was said in, then read that one.
    Answer from the lines, quoting who said what, and link each line you
    use with its ``link``."""
    admin = await caller_is_admin()
    owner = None if admin else current_owner_user_id.get()
    async with get_async_session() as session:
        if query is not None:
            return await _search(session, admin, owner, query)
        if meeting_id is not None:
            return await _meeting(session, admin, owner, meeting_id)
        if series_id is not None:
            return await _series(session, owner, series_id)
        svc = SeriesService(session, owner)
        series = [_brief(row.series) for row in await svc.series()]
        recent = await MeetingsService(session, owner).list_meetings(RECENT)
    return Overview(series=series, recent=[_meeting_brief(m, admin) for m in recent])


async def _meeting(
    session: AsyncSession, admin: bool, owner: int | None, meeting_id: int
) -> MeetingRead | Refused:
    svc = MeetingsService(session, owner)
    try:
        meeting = await svc.get(meeting_id)
    except MeetingNotFoundError as exc:
        return Refused(error=str(exc))
    kept = (await svc.notes_for([meeting_id])).get(meeting_id)
    lines = [
        MeetingLine(
            speaker=speaker,
            at=format_clock(line.start_seconds),
            text=line.text,
            link=meeting_link(meeting_id, line.id, admin),
        )
        for speaker, line in await svc.transcript(meeting)
    ]
    notes = (
        [MeetingNote(**p._asdict()) for p in note_points(kept.notes)]
        if kept and kept.notes
        else None
    )
    brief = _meeting_brief(meeting, admin).model_dump()
    return MeetingRead(**brief, notes=notes, lines=lines)


async def _series(
    session: AsyncSession, owner: int | None, series_id: int
) -> SeriesRead | Refused:
    try:
        record = await SeriesService(session, owner).read(series_id)
    except SeriesNotFoundError as exc:
        return Refused(error=str(exc))
    texts = {s.key: [i.text for i in s.items] for s in record.over_time}
    themes = [
        SeriesTheme(text=i.text, status=i.status or "")
        for section in record.sections
        for i in section.items
    ]
    brief = _brief(record.series).model_dump()
    return SeriesRead(
        **brief, themes=themes or None, **texts, meeting_ids=record.meetings
    )


def _brief(series: MeetingSeries) -> SeriesBrief:
    return SeriesBrief(
        series_id=series.id,  # type: ignore[arg-type]
        name=series_name(series),
        meetings=series.meetings,
        updated=series.written_at.date().isoformat(),
        headline=series.summary,
    )


def _meeting_brief(meeting: Meeting, admin: bool) -> MeetingBrief:
    return MeetingBrief(
        meeting_id=meeting.id,  # type: ignore[arg-type]
        title=meeting.title or None,
        day=meeting.held_at.date().isoformat(),
        status=status_label(meeting.status),
        reason=meeting.failure_reason,
        link=meeting_link(meeting.id, None, admin),  # type: ignore[arg-type]
    )


NOT_IN_A_CALL = "Pages are shown in a call: there is no meeting to show them in"


class PageBrief(BaseModel):
    """A page there is to show; one that ``asks`` shows your answer to its
    text, looked up afresh, not the text, and a board draws its own
    figures. ``kind`` says which it is."""

    model_config = FIGURES

    title: str
    text: str
    asks: bool
    kind: str


class PagesRead(BaseModel):
    """The pages, and which this meeting shows of its own (by title), each
    for ``seconds``; none chosen: the default, if there is one."""

    model_config = FIGURES

    pages: list[PageBrief]
    showing: list[str]
    seconds: int


async def meeting_pages(
    action: Literal["list", "show", "stop", "send"] = "list",
    pages: list[str] | None = None,
    seconds: int = PAGE_SECONDS,
    steps: list[BoardStep] | None = None,
    note: str = "",
) -> PagesRead | Refused:
    """The pages your tile shows in this meeting between answers. "list":
    the pages there are, and which this meeting shows. "show": show
    ``pages`` (their titles, as listed) in turn, each for ``seconds``; one
    page is held still. "stop": show none. Both only in a call, and only
    when asked to: say what you did in a few words. "send", in a call or
    not: ``steps`` in place of what the one steps page in ``pages`` draws,
    the page made if there is none; each step a bar of its parts, such as
    51 done and 16 not yet, with ``note`` for what they cover, with
    its dates ("Jan 4 to Jan 10"). Send only counts you have read,
    never made up."""
    meeting, choice = MEETING.get(), None
    if meeting is None and action in ("show", "stop"):
        return Refused(error=NOT_IN_A_CALL)
    async with get_async_session() as session:
        svc = PagesService(session, current_owner_user_id.get())
        every = await svc.pages()
        try:
            if action == "send":
                figures = StepsIn(steps=steps or [], note=note)
                await _send(session, every, pages or [], figures)
            if meeting is None:
                pass
            elif action in ("show", "stop"):
                ids = [] if action == "stop" else pages_named(every, pages or [])
                choice = await svc.choose(meeting, ids, seconds)
            else:
                choice = await svc.choice(meeting)
        except ValidationError as exc:
            return Refused(error=misfit(exc, StepsIn))
        except (PageNotFoundError, PageRefusedError) as exc:
            return Refused(error=str(exc))
    return PagesRead(
        pages=[
            PageBrief(title=p.title, text=p.text, asks=p.asks, kind=page_kind(p))
            for p in every
        ],
        showing=[
            p.title for p in chosen_pages(choice.page_ids if choice else [], every)
        ],
        seconds=choice.seconds if choice else PAGE_SECONDS,
    )


async def _send(
    session: AsyncSession, every: list[MeetingPage], titles: list[str], figures: StepsIn
) -> None:
    """``figures`` to the page of ``every`` so titled, made and added to
    them where there is none. An admin's go to any page listed, and one made
    for them has no owner, as Overseer's have; anyone else's, to their own."""
    if len(titles) != 1:
        raise PageRefusedError("Send figures to one page: its title in pages")
    admin, caller = await caller_is_admin(), current_owner_user_id.get()
    if not admin and caller is None:
        raise PageRefusedError("Only an admin sends figures to a page with no owner")
    theirs = [p for p in every if admin or p.owner_user_id == caller]
    try:
        (page,) = chosen_pages(pages_named(theirs, titles), theirs)
    except PageNotFoundError:
        svc = PagesService(session, None if admin else caller)
        page = await svc.add(PageIn(title=titles[0], board="steps"))
        every.append(page)
    await PagesService(session, page.owner_user_id).send(page.id, figures)  # type: ignore[arg-type]


class Leaving(BaseModel):
    """The meeting you were asked to leave: out of it once you have said
    goodbye."""

    model_config = FIGURES

    meeting_id: int


async def leave_meeting() -> Leaving | Refused:
    """Leave the meeting you are in, when someone in it asks you to. You go
    once you have said what you say next: a goodbye, in a few words."""
    meeting = MEETING.get()
    if meeting is None:
        return Refused(error="There is no meeting to leave: you are not in one")
    async with get_async_session() as session:
        svc = MeetingsService(session, current_owner_user_id.get())
        try:
            if (await svc.get(meeting)).status not in IN_PROGRESS:
                return Refused(error="That meeting is over: you have left it")
            await svc.ask_to_leave(meeting)
        except MeetingNotFoundError as exc:
            return Refused(error=str(exc))
    return Leaving(meeting_id=meeting)


register_tool(
    "meetings",
    meetings,
    effect="read",
    doing="Reading the meetings",
)
register_tool(
    "meeting_pages",
    meeting_pages,
    effect="writes",
    doing="Changing the pages on her tile",
)
register_tool(
    LEAVE_MEETING,
    leave_meeting,
    effect="writes",
    doing="Leaving the meeting",
    offered=lambda: MEETING.get() is not None,
)
