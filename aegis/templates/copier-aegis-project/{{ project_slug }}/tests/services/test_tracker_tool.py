"""The one tool an agent reads the tracker with (``tracker.tools``): asked
nothing, where things stand; a milestone and what is left in it; one item by
its number; or the items a label, a person or words narrow to."""

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.time import utcnow
from app.core.tools import result_data
from app.services.tracker import tools
from app.services.tracker.aggregates import items
from app.services.tracker.models import TrackerItem, TrackerMilestone
from app.services.tracker.service import TrackerService
from tests._session import opens

# Rows are written and read back in one test by construction.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture(autouse=True)
async def kept(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """One repo: two open milestones and a closed one, three items."""
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", "")
    monkeypatch.setattr(tools, "get_async_session", opens(async_db_session))
    source = await TrackerService(async_db_session).add_source("github", "acme/app")
    at: dict[str, Any] = {"source_id": source.id}
    async_db_session.add_all(
        [
            TrackerMilestone(
                **at, key="82", title="Meetings", open_items=5, closed_items=1
            ),
            TrackerMilestone(**at, key="95", title="Tracker", open_items=1),
            TrackerMilestone(**at, key="3", title="Old", state="closed"),
            TrackerItem(
                **at,
                key="10",
                title="Bot cannot leave",
                body="Asked aloud, it stays.",
                labels=["bug"],
                milestone_key="82",
                opened_at=utcnow(),
            ),
            TrackerItem(
                **at, key="11", title="Join a call", state="closed", milestone_key="82"
            ),
            TrackerItem(
                **at,
                key="12",
                title="Read the tracker",
                labels=["needs-decision"],
                milestone_key="95",
            ),
        ]
    )
    await async_db_session.commit()


async def _read(**asked: Any) -> dict[str, Any]:
    return result_data(await tools.tracker(**asked))


async def test_nothing_asked_says_where_things_stand() -> None:
    read = await _read()

    assert [m["number"] for m in read["milestones"]] == ["82", "95"]
    assert read["milestones"][0] == {
        "number": "82",
        "title": "Meetings",
        "source": "acme/app",
        "open": 1,
        "closed": 1,
    }
    assert (read["bugs"]["open"], read["bugs"]["opened"][-1]) == (1, 1)
    assert [s["location"] for s in read["sources"]] == ["acme/app"]


@pytest.mark.parametrize("asked", ["82", "meetings"])
async def test_a_milestone_by_number_or_name_lists_what_is_left(asked: str) -> None:
    read = await _read(milestone=asked)

    assert read["milestone"]["number"] == "82"
    assert [i["title"] for i in read["items"]] == ["Bot cannot leave"]


async def test_a_milestones_done_work_is_asked_for_by_state() -> None:
    read = await _read(milestone="82", state="closed")

    assert [i["number"] for i in read["items"]] == ["11"]


async def test_one_item_by_its_number_with_its_body() -> None:
    read = await _read(number=10)

    assert [(i["title"], i["body"]) for i in read["items"]] == [
        ("Bot cannot leave", "Asked aloud, it stays.")
    ]


@pytest.mark.parametrize("label", ["bug", "Bug"])
async def test_a_filter_narrows_the_items(label: str) -> None:
    read = await _read(label=label)

    assert [i["number"] for i in read["items"]] == ["10"]
    assert "body" not in read["items"][0]
    assert "note" not in read


async def test_a_label_is_found_as_it_is_said() -> None:
    read = await _read(label="needs decision")

    assert [i["number"] for i in read["items"]] == ["12"]


async def test_a_label_no_item_has_is_refused_with_those_there_are() -> None:
    """One that some item has, and none of those asked for, is an answer."""
    assert (await _read(label="blocked"))["error"] == (
        "No label blocked: bug, needs-decision"
    )
    assert "error" in await _read(label="blocked", milestone="82")
    assert (await _read(label="bug", state="closed"))["items"] == []


async def test_a_cut_list_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tools, "SHOWN", 1)

    assert (await _read(state="open"))["note"]


async def test_a_cut_list_past_the_fetch_cap_reports_the_real_total(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When matches exceed MOST_ITEMS, the note reports the true count."""
    from app.services.tracker import service as tracker_service

    source = (await TrackerService(async_db_session).sources())[0]
    assert source.id is not None
    async_db_session.add(
        TrackerItem(source_id=source.id, key="13", title="Third open item")
    )
    await async_db_session.commit()
    monkeypatch.setattr(tools, "SHOWN", 1)
    monkeypatch.setattr(tools, "MOST_ITEMS", 2)
    monkeypatch.setattr(tracker_service, "MOST_ITEMS", 2)

    read = await _read(state="open")

    assert len(read["items"]) == 1
    assert read["note"].startswith("1 of 3 ")


@pytest.mark.parametrize(
    "asked",
    [
        {"milestone": "404"},
        {"milestone": "  "},
        {"number": 404},
        {"source": "no/where"},
    ],
)
async def test_what_is_not_there_is_refused(asked: dict[str, Any]) -> None:
    assert "error" in await _read(**asked)


async def test_the_aggregate_counts_items_by_source_and_milestone(
    async_db_session: AsyncSession,
) -> None:
    found = await items(async_db_session, None)

    assert found.by_source == {"acme/app": {"open": 2, "closed": 1}}
    assert found.open_by_milestone == {
        "acme/app 82 Meetings": 1,
        "acme/app 95 Tracker": 1,
    }
    assert found.closed_by_milestone == {"acme/app 82 Meetings": 1}


async def test_a_number_finds_its_issue_whatever_else_is_asked() -> None:
    """11 is closed: narrowed to what is left, it would be said not to be."""
    read = await _read(number=11, milestone="82", state="open")

    assert [i["number"] for i in read["items"]] == ["11"]


async def test_a_milestone_counts_what_it_lists_not_pull_requests(
    async_db_session: AsyncSession,
) -> None:
    source = (await TrackerService(async_db_session).sources())[0]
    assert source.id is not None
    async_db_session.add(
        TrackerItem(
            source_id=source.id,
            key="13",
            title="A fix",
            milestone_key="82",
            pull_request=True,
        )
    )
    await async_db_session.commit()

    assert (await _read(milestone="82"))["milestone"]["open"] == 1


async def test_a_name_two_open_milestones_share_is_asked_back(
    async_db_session: AsyncSession,
) -> None:
    other = await TrackerService(async_db_session).add_source("github", "acme/web")
    assert other.id is not None
    async_db_session.add(TrackerMilestone(source_id=other.id, key="82", title="Web"))
    await async_db_session.commit()

    refused = (await _read(milestone="82"))["error"]
    assert "acme/app" in refused and "acme/web" in refused
    assert (await _read(milestone="82", source="Acme/Web"))["items"] == []
    assert (await _read(source="acme/web"))["bugs"]["open"] == 0
