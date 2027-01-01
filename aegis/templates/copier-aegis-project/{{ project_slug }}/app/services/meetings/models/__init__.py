"""Meetings tables: a meeting the bot was asked to join, the Google account
it joined as (an agent), who was in it, and what each of them said.

A person is one human across an owner's meetings; a participant is that
person as one call named them. Transcript times are seconds from the
moment the bot joined. The notes are one model pass over the finished
transcript (where the stack has a model), each item a row citing the lines
it came from; so is each person's guide, how to work with them, read
across the owner's meetings, and what each series of meetings (one link,
met again and again) keeps coming back to. Every link between them is a foreign key:
deleting a meeting deletes what was kept of it, and a deleted line takes
its citations with it. What was asked of a moment is a run of the runner
component's (``app.components.runner``), about the moment: no key ties it
here, so a meeting's runs are forgotten as it is deleted
(``domains.actions.runs.forget``).

``Notes`` and ``Guide`` are what the model writes and what the pages read;
the rows are how they are kept (``domains.notes``, ``domains.people``).

One module per domain the tables belong to (``accounts``, ``bot``,
``calendar``, ``moments``, ``notes``, ``pages``, ``people``, ``series``,
``tracked``), the meeting
itself (``meeting``), and what they all share (``base``). Importing this
package imports every table module, which is the point: a model never
imported is absent from ``SQLModel.metadata``, and alembic autogenerate
reads that metadata.
"""

# Search's SQLite tables, made beside these by every ``create_all``.
from app.services.meetings.domains.search import fts  # noqa: F401
from app.services.meetings.models.accounts import AgentImage, BotAccount
from app.services.meetings.models.actions import (
    IN_THE_APP,
    MOMENT,
    TONES,
    ActionChoice,
    Going,
    LineAbout,
    RunRecord,
    moment_of,
    subjects,
)
from app.services.meetings.models.base import (
    IN_PROGRESS,
    LEAVABLE,
    MOST_ERROR_CHARS,
    NOT_DONE,
    STILL_WANTED,
    UNKNOWN,
    MeetingStatus,
    Platform,
    fitted,
)
from app.services.meetings.models.bot import (
    ALREADY,
    CAMERA,
    CAPTIONS,
    CHAT,
    JOIN,
    LABEL,
    LEAVE,
    LEFT,
    MIC,
    MISSED,
    SHORTCUT,
    MeetingBotStep,
    Took,
)
from app.services.meetings.models.calendar import CalendarEvent
from app.services.meetings.models.meeting import (
    Caption,
    Meeting,
    MeetingParticipant,
    MeetingRecord,
    MeetingsCounts,
    TranscriptLine,
    TranscriptRow,
)
from app.services.meetings.models.moments import MeetingMoment, MomentRecord
from app.services.meetings.models.notes import (
    ActionItem,
    Commitment,
    Contradiction,
    FollowUp,
    KeptNotes,
    MeetingNoteItem,
    MeetingNoteLine,
    MeetingNotes,
    NoteItem,
    Notes,
    Position,
)
from app.services.meetings.models.pages import (
    BOARDS,
    LEAST_ASK_SECONDS,
    LEAST_PAGE_SECONDS,
    MOST_PARTS,
    MOST_STEPS,
    MOST_TITLE_CHARS,
    PAGE_SECONDS,
    Board,
    BoardRow,
    BoardStat,
    BoardStep,
    MeetingPage,
    MeetingPageChoice,
    PageIn,
    PagesShown,
    StepPart,
    StepsIn,
    TilePage,
)
from app.services.meetings.models.people import (
    GUIDE_SECTIONS,
    Guide,
    GuidePoint,
    GuideRecord,
    GuideRow,
    GuideSection,
    MeetingGuidePoint,
    MeetingGuidePointLine,
    MeetingPerson,
    PersonGuide,
    Quote,
    ThreadItem,
    ThreadSection,
)
from app.services.meetings.models.series import (
    OVER_TIME,
    MeetingSeries,
    MeetingTheme,
    MeetingThemeLine,
    SeriesNotes,
    SeriesRecord,
    SeriesRow,
    Theme,
)
from app.services.meetings.models.tracked import (
    MeetingTracked,
    MeetingTrackedChange,
    MeetingTrackedLine,
    SaidEpic,
    SaidItem,
    SaidUpdate,
    SaidWork,
)

__all__ = [
    "ALREADY",
    "CAMERA",
    "CAPTIONS",
    "CHAT",
    "JOIN",
    "LABEL",
    "LEAVE",
    "LEFT",
    "MIC",
    "MISSED",
    "SHORTCUT",
    "MeetingBotStep",
    "Took",
    "MOST_ERROR_CHARS",
    "fitted",
    "ActionChoice",
    "ActionItem",
    "AgentImage",
    "BOARDS",
    "Board",
    "BoardRow",
    "BoardStat",
    "BoardStep",
    "BotAccount",
    "CalendarEvent",
    "Caption",
    "Commitment",
    "Contradiction",
    "FollowUp",
    "GUIDE_SECTIONS",
    "Guide",
    "GuidePoint",
    "GuideRecord",
    "GuideRow",
    "GuideSection",
    "IN_PROGRESS",
    "IN_THE_APP",
    "KeptNotes",
    "LEAVABLE",
    "Meeting",
    "MeetingGuidePoint",
    "MeetingGuidePointLine",
    "MeetingMoment",
    "MeetingNoteItem",
    "MeetingNoteLine",
    "MeetingNotes",
    "LEAST_ASK_SECONDS",
    "LEAST_PAGE_SECONDS",
    "MOST_TITLE_CHARS",
    "MeetingPage",
    "MeetingPageChoice",
    "PageIn",
    "PAGE_SECONDS",
    "PagesShown",
    "MeetingParticipant",
    "MeetingPerson",
    "MeetingRecord",
    "MeetingsCounts",
    "MOMENT",
    "MOST_PARTS",
    "MOST_STEPS",
    "moment_of",
    "subjects",
    "MeetingSeries",
    "MeetingStatus",
    "MeetingTheme",
    "MeetingThemeLine",
    "MeetingTracked",
    "MeetingTrackedChange",
    "MeetingTrackedLine",
    "MomentRecord",
    "NOT_DONE",
    "NoteItem",
    "Notes",
    "OVER_TIME",
    "PersonGuide",
    "Platform",
    "Position",
    "Quote",
    "Going",
    "LineAbout",
    "RunRecord",
    "STILL_WANTED",
    "SaidEpic",
    "SaidItem",
    "SaidUpdate",
    "SaidWork",
    "SeriesNotes",
    "SeriesRecord",
    "SeriesRow",
    "StepPart",
    "StepsIn",
    "TONES",
    "Theme",
    "ThreadItem",
    "ThreadSection",
    "TilePage",
    "TranscriptLine",
    "TranscriptRow",
    "UNKNOWN",
]
