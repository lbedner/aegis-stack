"""The tracker service: work kept in one shape, whatever it came
from, and read back from the app's own tables."""

from datetime import timedelta

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.time import utcnow
from app.services.tracker.models import (
    TrackerItem,
    TrackerMilestone,
    TrackerSource,
)
from app.services.tracker.queries import bug_weeks
from app.services.tracker.service import (
    SourceConfiguredError,
    SourceNameError,
    SourceNotFoundError,
    TrackerService,
)

# Rows are written and read back in one test by construction.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def svc(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> TrackerService:
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", "")
    return TrackerService(async_db_session)


async def _kept(svc: TrackerService, location: str = "acme/app") -> int:
    """A source holding a milestone, two issues and a pull request."""
    source = await svc.add_source("github", location)
    assert source.id is not None
    svc.db.add(TrackerMilestone(source_id=source.id, key="7", title="Launch"))
    svc.db.add_all(
        [
            TrackerItem(
                source_id=source.id,
                key="1",
                title="Login is broken",
                labels=["bug", "auth"],
                assignees=["ada"],
                milestone_key="7",
            ),
            TrackerItem(
                source_id=source.id,
                key="2",
                title="Dark mode",
                body="Asked for by everyone",
                state="closed",
                labels=["bugfree", "needs-decision"],
            ),
            TrackerItem(
                source_id=source.id,
                key="3",
                title="Fix login",
                pull_request=True,
            ),
        ]
    )
    await svc.db.commit()
    return source.id


async def test_a_repo_is_added_once_whatever_its_case(svc: TrackerService) -> None:
    first = await svc.add_source("github", "Acme/App")
    again = await svc.add_source("github", "acme/app", owner_user_id=7)

    assert (again.id, again.location) == (first.id, "acme/app")
    # One nobody owned is theirs.
    assert [s.owner_user_id for s in await svc.sources()] == [7]
    await svc.add_source("github", "acme/app")
    assert [s.owner_user_id for s in await svc.sources()] == [7]


@pytest.mark.parametrize("name", ["app", "a/b/c", "https://github.com/a/b", "a/.."])
async def test_what_is_not_a_repo_is_refused(svc: TrackerService, name: str) -> None:
    with pytest.raises(SourceNameError):
        await svc.add_source("github", name)


async def test_items_are_found_by_any_of_what_they_say(svc: TrackerService) -> None:
    await _kept(svc)

    async def keys(**asked: object) -> list[str]:
        return sorted(i.key for i in await svc.items(**asked))  # type: ignore[arg-type]

    # A pull request is not work to do: only when asked for.
    assert await keys() == ["1", "2"]
    assert await keys(pull_requests=True) == ["1", "2", "3"]
    assert await keys(state="open") == ["1"]
    assert await keys(label="bug") == ["1"]
    # Said aloud, a label has no hyphen; it is still the whole of one.
    for said in ("needs-decision", "needs decision", "Needs_Decision"):
        assert await keys(label=said) == ["2"]
    assert await keys(label="needs") == []
    assert await keys(assignee="ada") == ["1"]
    assert await keys(milestone="7") == ["1"]
    assert await keys(text="EVERYONE") == ["2"]
    assert await keys(text="100%") == []
    every = await svc.items(pull_requests=True)
    rest = await svc.items(pull_requests=True, limit=2, offset=1)
    assert rest == every[1:]
    assert await svc.count_items() == 2
    assert await svc.count_items(pull_requests=True) == 3
    assert await svc.count_items(state="open") == 1
    assert await svc.count_items(label="needs decision") == 1
    assert await svc.count_items(assignee="ada") == 1
    assert await svc.count_items(milestone="7") == 1
    assert await svc.count_items(text="EVERYONE") == 1
    assert await svc.count_items(text="100%") == 0


async def test_the_labels_are_those_of_items(svc: TrackerService) -> None:
    source_id, other = await _kept(svc), await _kept(svc, "acme/site")
    svc.db.add_all(
        [
            TrackerItem(source_id=other, key="4", title="Ask", labels=["Design"]),
            TrackerItem(
                source_id=other,
                key="5",
                title="A fix",
                labels=["size-s"],
                pull_request=True,
            ),
        ]
    )
    await svc.db.commit()

    kept = ["auth", "bug", "bugfree", "needs-decision"]
    assert await svc.labels(source_id) == kept
    assert await svc.labels() == [*kept[:3], "Design", kept[3]]


async def test_a_source_is_asked_for_alone(svc: TrackerService) -> None:
    """Two repositories number their work alike."""
    app, site = await _kept(svc), await _kept(svc, "acme/site")

    for source_id in (app, site):
        found = await svc.items(source_id=source_id)
        assert [i.source_id for i in found] == [source_id] * 2
        [milestone] = await svc.milestones(source_id=source_id, state="open")
        assert milestone.source_id == source_id
    assert await svc.milestones(source_id=app, state="closed") == []
    assert len(await svc.items()) == 4


async def test_removing_a_source_takes_what_it_held_and_no_more(
    svc: TrackerService,
) -> None:
    source_id, other = await _kept(svc), await _kept(svc, "acme/site")

    await svc.remove_source(source_id)

    assert [s.id for s in await svc.sources()] == [other]
    left = [*await svc.items(pull_requests=True), *await svc.milestones()]
    assert [row.source_id for row in left] == [other] * 4
    with pytest.raises(SourceNotFoundError):
        await svc.remove_source(source_id)


async def test_a_repo_the_settings_name_is_not_removed_here(
    svc: TrackerService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It would be back at the next sync."""
    source_id = await _kept(svc)
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", "other/one, Acme/App")

    with pytest.raises(SourceConfiguredError, match="TRACKER_GITHUB_REPOS"):
        await svc.remove_source(source_id)
    # Listed as soon as it is named, scheduler or none.
    assert [s.location for s in await svc.sources()] == ["acme/app", "other/one"]


async def test_bug_weeks_count_what_opened_and_closed(
    async_db_session: AsyncSession,
) -> None:
    """Open now and a week ago, and each of the last eight weeks' new and
    closed, from the items labeled ``bug``; pull requests are left out."""
    source = TrackerSource(provider="github", location="acme/app", synced_at=utcnow())
    other = TrackerSource(provider="github", location="acme/site")  # never read
    async_db_session.add_all([source, other])
    await async_db_session.flush()
    ago = lambda days: None if days is None else utcnow() - timedelta(days=days)  # noqa: E731
    for key, (opened, closed, labels, pull) in enumerate(
        [
            (100, None, ["bug"], False),  # old, still open
            (10, 2, ["bug"], False),  # open a week ago, closed since
            (3, None, ["bug", "cli"], False),  # new this week
            (9, 8, ["bug"], False),  # came and went last week
            (90, 70, ["bug"], False),  # before the eight weeks
            (3, None, ["docs"], False),
            (3, None, ["bug"], True),
        ]
    ):
        async_db_session.add(
            TrackerItem(
                source_id=source.id,
                key=str(key),
                title=f"Item {key}",
                state="open" if closed is None else "closed",
                labels=labels,
                opened_at=ago(opened),
                closed_at=ago(closed),
                pull_request=pull,
            )
        )
    elsewhere = TrackerItem(
        source_id=other.id, key="1", title="Theirs", labels=["bug"], opened_at=ago(3)
    )
    async_db_session.add(elsewhere)
    await async_db_session.commit()

    found = await bug_weeks(async_db_session, source.id)
    every = await bug_weeks(async_db_session)
    theirs = await bug_weeks(async_db_session, other.id)

    assert (every.open, every.synced) == (3, True)
    assert (theirs.open, theirs.synced) == (1, False)
    assert (found.open, found.open_before, found.synced) == (2, 2, True)
    assert found.opened == [0, 0, 0, 0, 0, 0, 2, 1]
    assert found.closed == [0, 0, 0, 0, 0, 0, 1, 1]
