"""Changes to tracked work: proposed as cards, and made where the work is
tracked once one is approved, never before."""

from typing import Any

import httpx
import pytest
from sqlalchemy.exc import OperationalError
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import result_data
from app.services import change_queue
from app.services.change_queue import PendingChange
from app.services.change_queue import tools as queue_tools
from app.services.tracker import tools
from app.services.tracker.domains import changes
from app.services.tracker.service import (
    CLOSE_ITEM,
    COMMENT,
    EDIT_MILESTONE,
    MOVE_ITEM,
    NEW_ITEM,
    NEW_MILESTONE,
    TrackerService,
)
from tests._change_queue import card_lines
from tests._session import opens
from tests._tracker import REPO, FakeRepo, issue, milestone

# Rows are written and read back in one test by construction.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
async def svc(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, repo: FakeRepo
) -> TrackerService:
    """The tracker with ``acme/app`` synced."""
    service = TrackerService(async_db_session)
    source = await service.add_source("github", REPO)
    await service.sync(source.id or 0)
    return service


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    fake = FakeRepo(monkeypatch)
    fake.milestones = [milestone(7, "Launch"), milestone(8, "Later")]
    fake.issues = [issue(1, "Login is broken", milestone={"number": 7})]
    return fake


async def _propose(
    svc: TrackerService, kind: str, source: str = REPO, **payload: Any
) -> PendingChange:
    return await change_queue.propose(
        svc.db, kind, {"source": source, **payload}, owner_user_id=None
    )


@pytest.mark.parametrize(
    ("kind", "payload", "sent", "card"),
    [
        (
            NEW_ITEM,
            {"title": "Export invoices", "body": "x" * 900, "milestone": "7"},
            (
                "POST",
                "/issues",
                {"title": "Export invoices", "body": "x" * 900, "milestone": 7},
            ),
            # All of what is sent is on the card, however long.
            {"Title": "Export invoices", "Milestone": "#7 Launch", "Text": "x" * 900},
        ),
        (
            MOVE_ITEM,
            {"item": 1, "milestone": 8},
            ("PATCH", "/issues/1", {"milestone": 8}),
            {"Item": "#1 Login is broken", "To": "#8 Later"},
        ),
        (
            MOVE_ITEM,
            {"item": "1", "milestone": None},
            ("PATCH", "/issues/1", {"milestone": None}),
            {"Item": "#1 Login is broken", "To": "None: out of its milestone"},
        ),
        (
            EDIT_MILESTONE,
            {"milestone": "7", "due_on": "2031-03-10", "description": ""},
            (
                "PATCH",
                "/milestones/7",
                {"description": "", "due_on": "2031-03-10T12:00:00Z"},
            ),
            {
                "Milestone": "#7 Launch",
                "New description": "None",
                "New due date": "Mar 10, 2031",
            },
        ),
        (
            NEW_MILESTONE,
            {"title": "Search", "description": "Find it", "due_on": "2031-03-10"},
            (
                "POST",
                "/milestones",
                {
                    "title": "Search",
                    "description": "Find it",
                    "due_on": "2031-03-10T12:00:00Z",
                },
            ),
            {"Title": "Search", "Description": "Find it", "Due": "Mar 10, 2031"},
        ),
        (
            CLOSE_ITEM,
            {"item": "1", "why": "it shipped"},
            ("PATCH", "/issues/1", {"state": "closed", "state_reason": "completed"}),
            {"Item": "#1 Login is broken", "Why": "it shipped"},
        ),
        (
            COMMENT,
            {"item": "1", "body": "Fixed in 2.0", "why": "it shipped"},
            ("POST", "/issues/1/comments", {"body": "Fixed in 2.0"}),
            {
                "Item": "#1 Login is broken",
                "Comment": "Fixed in 2.0",
                "Why": "it shipped",
            },
        ),
    ],
)
async def test_an_approved_change_is_made_where_it_is_tracked(
    svc: TrackerService,
    repo: FakeRepo,
    kind: str,
    payload: dict[str, Any],
    sent: tuple[str, str, Any],
    card: dict[str, str],
) -> None:
    row = await _propose(svc, kind, **payload)
    assert await card_lines(svc.db, row) == {"In": REPO, **card}
    assert repo.made == []

    await change_queue.approve_row(svc.db, row)

    ((method, path, body),) = repo.made
    if isinstance(body.get("milestone"), dict):  # as GitHub answered it
        body["milestone"] = body["milestone"]["number"]
    assert (method, path, body) == sent
    assert "https://github.com/acme/app/" in (row.result or {})["note"]


async def test_a_change_shows_here_without_another_sync(
    svc: TrackerService, repo: FakeRepo
) -> None:
    for kind, payload in (
        (NEW_ITEM, {"title": "Export invoices", "milestone": "8"}),
        (MOVE_ITEM, {"item": "1", "milestone": "8"}),
        (EDIT_MILESTONE, {"milestone": "8", "title": "Soon"}),
        (NEW_MILESTONE, {"title": "Search"}),
        (CLOSE_ITEM, {"item": "1"}),
    ):
        await change_queue.approve_row(svc.db, await _propose(svc, kind, **payload))
    found = await svc.items(milestone="8")
    assert {i.title for i in found} == {"Export invoices", "Login is broken"}
    assert {i.title: i.state for i in found}["Login is broken"] == "closed"
    assert {m.title for m in await svc.milestones()} == {"Launch", "Soon", "Search"}


async def test_an_item_goes_in_a_milestone_that_waits_with_it(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """Proposed together, the milestone has no number to give until its own
    card is approved: the item names it, and waits for it."""
    under = await _propose(svc, NEW_MILESTONE, title="Search")
    row = await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="search")
    assert (await card_lines(svc.db, row))["Milestone"] == "search (not made yet)"

    with pytest.raises(ValueError, match="No milestone search .* approve its card"):
        await change_queue.approve_row(svc.db, row)
    assert repo.made == []

    await change_queue.approve_row(svc.db, under)
    ((_, _, made),) = [m for m in repo.made if m[1] == "/milestones"]
    (kept,) = [m for m in await svc.milestones() if m.title == made["title"]]
    assert (await card_lines(svc.db, row))["Milestone"] == f"#{kept.key} Search"
    await change_queue.approve_row(svc.db, row)
    (item,) = await svc.items(milestone=kept.key)
    assert item.title == "Find by date"
    assert (row.result or {})["key"] == item.key


async def test_an_item_whose_new_milestone_was_turned_down_goes_in_none(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """No card is left to approve first, so waiting for one would keep the
    item from ever being made."""
    under = await _propose(svc, NEW_MILESTONE, title="Search")
    row = await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="Search")
    await change_queue.reject_row(svc.db, under)
    assert "Milestone" not in await card_lines(svc.db, row)
    await change_queue.approve_row(svc.db, row)
    assert repo.made == [("POST", "/issues", {"title": "Find by date"})]


async def test_a_new_milestone_is_followed_by_its_card_not_its_title(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """Any letters, and wherever the milestone is by now: renamed there, or
    never kept here."""
    under = await _propose(svc, NEW_MILESTONE, title="École")
    row = await _propose(svc, NEW_ITEM, title="Find a school", new_milestone="école")
    await change_queue.approve_row(svc.db, under)
    (made,) = [m for m in await svc.milestones() if m.title == "École"]
    await svc.db.delete(made)
    await svc.db.commit()

    await change_queue.approve_row(svc.db, row)
    assert repo.made[-1][2]["milestone"]["number"] == int(made.key)


async def test_a_new_milestone_waits_though_a_closed_one_had_its_title(
    svc: TrackerService, repo: FakeRepo
) -> None:
    (old,) = [m for m in await svc.milestones() if m.title == "Later"]
    old.state = "closed"
    svc.db.add(old)
    await _propose(svc, NEW_MILESTONE, title="Later")
    row = await _propose(svc, NEW_ITEM, title="Someday", new_milestone="Later")
    assert (await card_lines(svc.db, row))["Milestone"] == "Later (not made yet)"


async def test_a_new_milestone_nobody_proposed_is_refused(svc: TrackerService) -> None:
    with pytest.raises(ValueError, match="No milestone Serach"):
        await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="Serach")


async def test_a_new_milestone_turned_down_takes_no_more_items(
    svc: TrackerService,
) -> None:
    under = await _propose(svc, NEW_MILESTONE, title="Search")
    await change_queue.reject_row(svc.db, under)
    with pytest.raises(ValueError, match="Search .* turned down"):
        await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="Search")


async def test_a_new_milestone_made_but_not_read_back_is_found_once_synced(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """Approved, with no number in what came back: not a no either."""
    under = await _propose(svc, NEW_MILESTONE, title="Search")
    row = await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="Search")
    await change_queue.approve_row(svc.db, under)
    under.result = {k: v for k, v in (under.result or {}).items() if k != "key"}
    svc.db.add(under)
    (made,) = [m for m in await svc.milestones() if m.title == "Search"]
    made.title = "Not read yet"
    await svc.db.flush()
    with pytest.raises(ValueError, match="No milestone Search"):
        await change_queue.approve_row(svc.db, row)
    made.title = "Search"
    await svc.db.flush()
    assert (await card_lines(svc.db, row))["Milestone"] == f"#{made.key} Search"


async def test_an_item_whose_milestone_was_taken_back_says_so(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """Withdrawn by who proposed it is not a no, though an earlier one of its
    title was: the milestone is not dropped unsaid."""
    before = await _propose(svc, NEW_MILESTONE, title="Search")
    await change_queue.reject_row(svc.db, before)
    under = await change_queue.propose(
        svc.db,
        NEW_MILESTONE,
        {"source": REPO, "title": "Search"},
        owner_user_id=None,
        proposed_by_agent="helper",
    )
    row = await _propose(svc, NEW_ITEM, title="Find by date", new_milestone="Search")
    await change_queue.withdraw_rows(svc.db, [under], agent_slug="helper")
    with pytest.raises(ValueError, match="No milestone Search"):
        await change_queue.approve_row(svc.db, row)
    assert repo.made == []


async def test_a_rejected_change_never_leaves_the_app(
    svc: TrackerService, repo: FakeRepo
) -> None:
    row = await _propose(svc, COMMENT, item="1", body="No")
    await change_queue.reject_row(svc.db, row)
    with pytest.raises(ValueError, match="already rejected"):
        await change_queue.approve_row(svc.db, row)
    assert repo.made == []


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (httpx.Response(403, json={"message": "no"}), "needs write on Issues"),
        (httpx.Response(404, json={"message": "no"}), "cannot write there"),
        (httpx.Response(401, json={"message": "no"}), "refused the token"),
        (httpx.Response(422, json={"message": "Title is bad"}), "Title is bad"),
        (httpx.Response(429, headers={"retry-after": "120"}), "another 2 min"),
        (httpx.ConnectError("no route"), "no route"),
        # It may have been made: the card says so rather than invite a twin.
        (httpx.ReadTimeout("slow"), "look there before approving it again"),
        (httpx.ReadError("reset"), "look there before approving it again"),
        (httpx.Response(502), "look there before approving it again"),
    ],
)
async def test_a_refusal_stays_on_the_card_with_why(
    svc: TrackerService,
    repo: FakeRepo,
    answer: httpx.Response | httpx.HTTPError,
    why: str,
) -> None:
    repo.refuse_writes = answer
    row = await _propose(svc, COMMENT, item="1", body="Hi")
    with pytest.raises(ValueError, match=why):
        await change_queue.approve_row(svc.db, row)
    assert row.status == "pending" and why in (row.result or {})["error"]


async def test_without_a_token_it_says_what_to_set(
    svc: TrackerService, repo: FakeRepo
) -> None:
    repo.store.values.clear()
    row = await _propose(svc, COMMENT, item="1", body="Hi")
    with pytest.raises(ValueError, match="TRACKER_GITHUB_TOKEN"):
        await change_queue.approve_row(svc.db, row)


async def test_what_was_made_but_not_kept_is_not_made_again(
    svc: TrackerService, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: Any) -> None:
        raise OperationalError("insert", {}, Exception("disk full"))

    monkeypatch.setattr(changes, "keep", broken)
    row = await _propose(svc, NEW_ITEM, title="Once")
    await change_queue.approve_row(svc.db, row)
    assert row.status == "approved" and len(repo.made) == 1


@pytest.mark.parametrize(
    "item", ["1/../../../other/repo/issues/2", "abc", "", "\u0661"]
)
async def test_only_a_number_reaches_the_address(
    svc: TrackerService, repo: FakeRepo, item: str
) -> None:
    row = await _propose(svc, COMMENT, item=item, body="Hi")
    with pytest.raises(ValueError, match="not a number"):
        await change_queue.approve_row(svc.db, row)
    assert repo.made == []


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        (NEW_ITEM, {"title": ""}),
        (NEW_ITEM, {"title": "Both", "milestone": "7", "new_milestone": "Search"}),
        (NEW_MILESTONE, {"title": ""}),
        (CLOSE_ITEM, {}),
        (MOVE_ITEM, {"item": "1"}),
        (EDIT_MILESTONE, {"milestone": "7"}),
        (COMMENT, {"item": "1", "body": ""}),
        (COMMENT, {"item": "1", "body": "Hi", "repo": "else/where"}),
    ],
)
async def test_a_change_that_says_too_little_is_not_filed(
    svc: TrackerService, kind: str, payload: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="invalid tracker"):
        await _propose(svc, kind, **payload)


async def test_a_card_for_a_source_since_removed_says_so(
    svc: TrackerService, repo: FakeRepo
) -> None:
    row = await _propose(svc, COMMENT, item="1", body="Hi")
    (source,) = await svc.sources()
    await svc.remove_source(source.id or 0)
    card = await card_lines(svc.db, row)
    assert f"No source {REPO}" in card["No longer applies"]
    with pytest.raises(ValueError, match=f"No source {REPO}"):
        await change_queue.approve_row(svc.db, row)


async def test_a_change_to_what_is_not_tracked_is_not_filed(
    svc: TrackerService,
) -> None:
    with pytest.raises(ValueError, match=f"No source gone/away: {REPO}"):
        await _propose(svc, COMMENT, source="gone/away", item="1", body="Hi")
    row = await _propose(svc, COMMENT, source="Acme/App", item="1", body="Hi")
    assert row.payload["source"] == REPO


async def test_an_answer_that_makes_no_sense_is_not_asked_for_again(
    svc: TrackerService, repo: FakeRepo
) -> None:
    repo.refuse_writes = httpx.Response(201, text="<html>")
    row = await _propose(svc, NEW_ITEM, title="Once")
    await change_queue.approve_row(svc.db, row)
    assert row.status == "approved"


async def test_each_of_many_is_kept_as_it_is_made(
    svc: TrackerService, repo: FakeRepo
) -> None:
    """A failure further on takes back nothing GitHub already made."""
    payloads = [{"source": REPO, "item": "1", "body": f"No {n}"} for n in (1, 2)]
    rows = await change_queue.propose_many(
        svc.db, COMMENT, payloads, owner_user_id=None
    )
    await svc.db.commit()
    done = await change_queue.approve_rows(svc.db, rows)
    assert done.approved == len(repo.made) == 2
    await svc.db.rollback()
    for row in rows:
        await svc.db.refresh(row)
    assert [row.status for row in rows] == ["approved", "approved"]


@pytest.fixture
def agent(svc: TrackerService, monkeypatch: pytest.MonkeyPatch) -> TrackerService:
    monkeypatch.setattr(queue_tools, "get_async_session", opens(svc.db))
    monkeypatch.setattr(queue_tools, "_owner", lambda: None)
    return svc


async def test_an_agent_proposes_and_nothing_is_made(
    agent: TrackerService, repo: FakeRepo
) -> None:
    filed = result_data(
        await tools.tracker_change("move_item", REPO, item="1", milestone="8")
    )
    assert filed["change_type"] == MOVE_ITEM and filed["status"] == "pending"
    assert repo.made == []


async def test_an_agent_is_told_what_a_change_does_not_take(
    agent: TrackerService,
) -> None:
    refused = result_data(await tools.tracker_change("comment", REPO, title="Hi"))
    assert "title" in refused["error"] and "not permitted" in refused["error"]
