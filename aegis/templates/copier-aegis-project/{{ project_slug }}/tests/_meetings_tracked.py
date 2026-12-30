"""A meeting whose talk is sorted into the tracked work of ``acme/app``
(``tests/_tracker``): the repo synced, whoever owns the meeting an admin, and
what the model answers written against the ids of the lines said."""

from collections.abc import Callable
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services import change_queue
from app.services.change_queue import PendingChange
from app.services.meetings.domains.tracked import queries
from app.services.tracker.service import NEW_ITEM, NEW_MILESTONE, TrackerService
from tests._meetings import MEET, ended
from tests._tracker import REPO, FakeRepo, issue, milestone, run_by_admins

Answer = Callable[[list[int]], dict[str, Any]]


async def synced_repo(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> FakeRepo:
    """``acme/app``: one epic, Launch, with one item, and one item beside it."""
    fake = FakeRepo(monkeypatch)
    fake.milestones = [milestone(7, "Launch")]
    fake.issues = [
        issue(1, "Login is broken", milestone={"number": 7}),
        issue(2, "Export is slow"),
    ]
    run_by_admins(monkeypatch)
    svc = TrackerService(session)
    await svc.sync((await svc.add_source("github", REPO)).id or 0)
    return fake


async def proposed(
    session: AsyncSession, owner: int | None = None
) -> tuple[int, list[PendingChange]]:
    """A meeting of ``owner``'s that proposed an epic, Cats, and an item under
    it, from the one line said, without a model: its id and its cards."""
    line = ("Ada", "The cats need a new vet.")
    meeting_id, lines = await ended(session, owner, line, url=MEET)
    epic = await change_queue.propose(
        session, NEW_MILESTONE, {"source": REPO, "title": "Cats"}, owner_user_id=owner
    )
    item = await change_queue.propose(
        session,
        NEW_ITEM,
        {"source": REPO, "title": "Find a vet", "new_milestone": "Cats"},
        owner_user_id=owner,
    )
    queries.keep(session, meeting_id, [(epic, lines), (item, lines)])
    await session.commit()
    return meeting_id, [epic, item]
