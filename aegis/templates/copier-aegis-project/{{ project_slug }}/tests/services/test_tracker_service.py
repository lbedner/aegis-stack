"""The tracker service (#1918): work kept in one shape, whatever it came
from, and read back from the app's own tables."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.services.tracker.models import TrackerItem, TrackerMilestone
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


async def _kept(svc: TrackerService) -> int:
    """A source holding a milestone, two issues and a pull request."""
    source = await svc.add_source("github", "acme/app")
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
                labels=["bugfree"],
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


async def test_a_provider_nobody_wrote_is_refused(svc: TrackerService) -> None:
    with pytest.raises(SourceNameError, match="jira"):
        await svc.add_source("jira", "APP")


async def test_items_are_found_by_any_of_what_they_say(svc: TrackerService) -> None:
    await _kept(svc)

    async def keys(**asked: object) -> list[str]:
        return sorted(i.key for i in await svc.items(**asked))  # type: ignore[arg-type]

    # A pull request is not work to do: only when asked for.
    assert await keys() == ["1", "2"]
    assert await keys(pull_requests=True) == ["1", "2", "3"]
    assert await keys(state="open") == ["1"]
    assert await keys(label="bug") == ["1"]
    assert await keys(assignee="ada") == ["1"]
    assert await keys(milestone="7") == ["1"]
    assert await keys(text="EVERYONE") == ["2"]
    assert await keys(text="100%") == []


async def test_removing_a_source_takes_what_it_held(svc: TrackerService) -> None:
    source_id = await _kept(svc)
    await svc.remove_source(source_id)

    assert await svc.sources() == []
    assert await svc.items(pull_requests=True) == []
    assert await svc.milestones() == []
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
