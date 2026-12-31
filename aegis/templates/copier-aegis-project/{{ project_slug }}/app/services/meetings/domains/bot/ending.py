"""How a run ends: as what (``MeetingStatus``) and why, the time it was held
up counted (``clock_gap``)."""

from datetime import datetime
import time

from app.core.formatting import format_span
from app.core.time import clock_gap, utcnow
from app.services.meetings.domains.bot.row import STALE_SECONDS
from app.services.meetings.models import MeetingStatus


class RunEnded(Exception):  # noqa: N818 - control flow, not an error
    """The run ends here, as ``status``; a row already done (ended by
    another process) keeps what it says."""

    def __init__(
        self,
        status: MeetingStatus,
        reason: str | None = None,
        left_at: datetime | None = None,
    ) -> None:
        self.status, self.reason, self.left_at = status, reason, left_at


class Clock:
    """What a run has lost since it was asked for (``held_up``): waiting for
    a worker, then to the computer asleep. Each look says so (``seen``), so
    a sleep that ended the run is told from one it came back from.
    ``ends_at`` is when its calendar says the meeting ends, if any does."""

    def __init__(self, asked_at: datetime, ends_at: datetime | None = None) -> None:
        self.ends_at = ends_at
        # The gap as it was asked for: what it has grown by since is lost.
        self.began = clock_gap() - (utcnow() - asked_at).total_seconds()
        self.woke = float("-inf")
        self.in_call = False
        self._from_now()

    def _from_now(self) -> None:
        self.last_in, self.gap = utcnow(), clock_gap()
        self.cut: tuple[datetime, float] | None = None

    def held_up(self) -> float:
        """The seconds since it was asked for that the run did not have."""
        return clock_gap() - self.began

    @property
    def late(self) -> bool:
        return self.held_up() >= STALE_SECONDS

    def joined(self) -> None:
        """In the call from now: what was lost before is not a cut."""
        self.in_call = True
        self._from_now()

    def seen(self, others: bool) -> None:
        """Still going. Back among ``others`` for a while after a sleep, it
        was not cut off: just after waking, the page still shows who was
        there before."""
        now, gap = time.monotonic(), clock_gap()
        slept = gap - self.gap
        if slept >= STALE_SECONDS:
            since, before = self.cut or (self.last_in, 0.0)
            self.cut, self.woke = (since, before + slept), now
        elif others and now - self.woke >= STALE_SECONDS:
            self.cut = None
        self.last_in, self.gap = utcnow(), gap

    def missed(self, why: str) -> RunEnded:
        """Never in the call: ``why``, after how long it was held up."""
        if self.late:
            held = format_span(round(self.held_up()))
            why = (
                f"Held up for {held} (the computer slept, or no worker took it). {why}"
            )
        return RunEnded(MeetingStatus.MISSED, why)

    def not_over(self) -> None:
        """Held up past when its calendar says the meeting ends, the run ends
        here, rather than knock at an empty room."""
        if self.late and self.ends_at is not None and self.ends_at <= utcnow():
            raise self.missed("The calendar says it was over by then")

    def over(self) -> RunEnded:
        """Out of the call: left, or cut off where a sleep took it out; when
        it was last in it before the sleep."""
        self.seen(others=False)
        since, slept = self.cut or (None, 0.0)
        if since is None:
            return RunEnded(MeetingStatus.LEFT)
        reason = f"The computer slept for {format_span(round(slept))} during the call"
        return RunEnded(MeetingStatus.CUT_OFF, reason, since)

    def broke(self, why: str) -> RunEnded:
        """Something raised: a failure, unless the computer has just slept
        and taken the page or the network with it."""
        ended = self.over()
        if ended.status == MeetingStatus.LEFT:  # no sleep to blame
            return RunEnded(MeetingStatus.FAILED, why)
        if not self.in_call:
            return self.missed(why)
        return RunEnded(ended.status, f"{ended.reason}. {why}", ended.left_at)
