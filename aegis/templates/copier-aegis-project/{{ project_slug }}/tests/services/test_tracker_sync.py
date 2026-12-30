"""GitHub kept in the tracker's tables: all of it once, then only
what changed, never losing what a cut-short or failed read did not see."""

import asyncio
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import github
from app.core.config import settings
from app.core.time import utcnow
from app.core.webhooks import Event
from app.services.system.models import ComponentStatusType
from app.services.tracker import jobs
from app.services.tracker.adapters import github as adapter
from app.services.tracker.domains import sync as syncing
from app.services.tracker.event_hooks import LISTENERS
from app.services.tracker.health import check_tracker_service_health
from app.services.tracker.models import TrackerItem, TrackerMilestone, TrackerSource
from app.services.tracker.service import (
    SYNCED,
    SyncFailedError,
    SyncUnderWayError,
    TrackerService,
)
from tests._changes import announced
from tests._services import Reruns
from tests._session import opens
from tests._tracker import REPO, STAMP, FakeRepo, being_read, issue, milestone

# Each test syncs more than once to see what changes between runs.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    return FakeRepo(monkeypatch)


@pytest.fixture
def svc(async_db_session: AsyncSession, repo: FakeRepo) -> TrackerService:
    return TrackerService(async_db_session)


@pytest.fixture
async def source(svc: TrackerService) -> TrackerSource:
    return await svc.add_source("github", REPO)


async def _sync(svc: TrackerService, source: TrackerSource) -> None:
    await svc.sync(source.id or 0)


async def _titles(svc: TrackerService) -> dict[str, str]:
    return {item.key: item.title for item in await svc.items(pull_requests=True)}


class TestASyncAgain(Reruns):
    writes = (TrackerSource, TrackerMilestone, TrackerItem)
    touches = {"synced_at", "cursor"}

    @pytest.fixture(autouse=True)
    def _a_repo(self, repo: FakeRepo) -> None:
        repo.milestones = [milestone(7, "Launch")]
        repo.issues = [issue(1, "Old")]

    async def run(self, db: AsyncSession) -> None:
        svc = TrackerService(db)
        await _sync(svc, await svc.add_source("github", REPO))


async def test_the_first_sync_takes_everything(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    repo.milestones = [
        milestone(
            7, "Launch", due_on="2026-12-31T08:00:00Z", open_issues=3, closed_issues=1
        )
    ]
    repo.issues = [
        issue(
            1,
            "Login is broken",
            labels=[{"name": "bug"}],
            assignees=[{"login": "ada"}],
            milestone={"number": 7},
        ),
        issue(
            2,
            "Dark mode",
            state="closed",
            state_reason="completed",
            closed_at=STAMP.format(day=3),
            day=3,
            parent_issue_url=f"{github.API}/repos/{REPO}/issues/1",
        ),
        issue(3, "Fix login", pull_request={"merged_at": None}, draft=True),
    ]
    await _sync(svc, source)

    (launch,) = await svc.milestones()
    assert (launch.key, launch.title) == ("7", "Launch")
    assert launch.due_on == date(2026, 12, 31)
    assert (launch.open_items, launch.closed_items) == (3, 1)
    items = {i.key: i for i in await svc.items(pull_requests=True)}
    assert set(items) == {"1", "2", "3"}
    assert (items["1"].labels, items["1"].assignees) == (["bug"], ["ada"])
    assert (items["1"].milestone_key, items["1"].author) == ("7", "ada")
    assert items["1"].body == "About Login is broken"
    assert items["2"].closed_at == datetime(2026, 12, 3, 9)
    assert items["2"].parent_key == "1"
    assert items["2"].extra == {"state_reason": "completed"}
    assert items["3"].pull_request and not items["1"].pull_request
    assert source.synced_at is not None and source.error is None


async def test_after_that_only_what_changed_is_asked_for(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    repo.issues = [issue(1, "Old", day=1), issue(2, "Newer", day=2)]
    await _sync(svc, source)
    repo.issues[0] = issue(1, "Renamed", day=5, state="closed")
    await _sync(svc, source)

    assert repo.asked_for("issues")[-1].url.params["since"] == STAMP.format(day=2)
    assert await _titles(svc) == {"1": "Renamed", "2": "Newer"}

    for _ in range(2):  # nothing has since: it costs a 304
        await _sync(svc, source)
    for what in ("milestones", "issues"):
        assert "if-none-match" in repo.asked_for(what)[-1].headers


async def test_a_sync_cut_short_carries_on_from_where_it_got_to(
    svc: TrackerService,
    source: TrackerSource,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter, "MOST_PAGES", 2)
    repo.per_page = 2
    repo.issues = [issue(n, f"Issue {n}", day=n) for n in range(1, 8)]

    await _sync(svc, source)
    assert set(await _titles(svc)) == {"1", "2", "3", "4"}
    await _sync(svc, source)
    assert set(await _titles(svc)) == {str(n) for n in range(1, 8)}


async def test_a_read_that_fails_partway_keeps_what_it_read(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    """Or a large repo that always fails somewhere would never be taken in."""
    repo.per_page = 2
    repo.issues = [issue(n, f"Issue {n}", day=n) for n in range(1, 8)]
    # The milestones, two pages of issues, then nothing more.
    repo.refuse, repo.refuse_after = 500, 3
    with pytest.raises(SyncFailedError):
        await _sync(svc, source)
    assert set(await _titles(svc)) == {"1", "2", "3", "4"}
    assert source.synced_at is None

    repo.refuse = None
    await _sync(svc, source)
    assert repo.asked_for("issues")[3].url.params["since"] == STAMP.format(day=4)
    assert set(await _titles(svc)) == {str(n) for n in range(1, 8)}


async def test_an_item_read_twice_in_one_sync_is_kept_as_last_seen(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    """Changed while its list was being read, it is on two pages."""
    repo.issues = [issue(1, "Before", day=1), issue(1, "After", day=2)]
    await _sync(svc, source)

    assert await _titles(svc) == {"1": "After"}


async def test_a_milestone_gone_from_github_goes_only_when_all_were_read(
    svc: TrackerService,
    source: TrackerSource,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo.per_page = 1
    repo.milestones = [milestone(n, f"M{n}") for n in (1, 2, 3)]
    await _sync(svc, source)
    # The first page never changes: its 304 would hide the rest.
    del repo.milestones[1]

    monkeypatch.setattr(adapter, "MOST_PAGES", 1)
    await _sync(svc, source)
    assert {m.key for m in await svc.milestones()} == {"1", "2", "3"}
    monkeypatch.setattr(adapter, "MOST_PAGES", 9)
    await _sync(svc, source)
    assert {m.key for m in await svc.milestones()} == {"1", "3"}


@pytest.mark.parametrize(
    ("status", "says"), [(401, "refused"), (404, REPO), (500, "500")]
)
async def test_a_failure_is_kept_on_the_source_with_the_last_good_copy(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo, status: int, says: str
) -> None:
    repo.issues = [issue(1, "Kept")]
    await _sync(svc, source)
    good = source.synced_at
    repo.refuse = status

    with pytest.raises(SyncFailedError, match=says):
        await _sync(svc, source)
    assert says in (source.error or "") and source.synced_at == good
    assert await _titles(svc) == {"1": "Kept"}

    repo.refuse = None
    await _sync(svc, source)
    assert source.error is None


async def test_the_owners_connected_account_reads_it_else_the_pasted_token(
    svc: TrackerService, repo: FakeRepo
) -> None:
    await github.keep_connected(7, "theirs", "ada@example.com")
    source = await svc.add_source("github", REPO, owner_user_id=7)
    # Added again by someone with no account connected: still read as 7.
    await svc.add_source("github", REPO, owner_user_id=8)
    await _sync(svc, source)
    assert set(repo.tokens) == {"theirs"}

    repo.asked.clear()
    await github.forget_connected(7, "ada@example.com")
    await _sync(svc, source)
    assert set(repo.tokens) == {"pasted"}

    repo.store.values.clear()
    with pytest.raises(SyncFailedError, match="TRACKER_GITHUB_TOKEN"):
        await _sync(svc, source)


async def test_the_scheduled_sync_takes_up_the_repos_the_settings_name(
    svc: TrackerService, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", f"{REPO}, not-a-repo,{REPO}")
    monkeypatch.setattr(jobs, "get_async_session", opens(svc.db))
    repo.issues = [issue(1, "Found")]

    ids = await jobs.sync_tracker_job()
    assert len(ids) == 1 and await jobs.sync_tracker_job() == ids
    await jobs.sync_tracker_for(ids[0])
    assert await _titles(svc) == {"1": "Found"}
    # Removed since it was queued: nothing to do.
    await jobs.sync_tracker_for(0)


async def test_health_says_what_is_kept_and_what_fails(
    svc: TrackerService, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.services.tracker.health.get_async_session", opens(svc.db))
    assert (await check_tracker_service_health()).status is ComponentStatusType.INFO

    repo.issues = [issue(1, "One")]
    source = await svc.add_source("github", REPO)
    await _sync(svc, source)
    healthy = await check_tracker_service_health()
    assert healthy.status is ComponentStatusType.HEALTHY
    assert (healthy.metadata["sources"], healthy.metadata["open_items"]) == (1, 1)

    repo.refuse = 401
    with pytest.raises(SyncFailedError):
        await _sync(svc, source)
    failing = await check_tracker_service_health()
    assert failing.status is ComponentStatusType.WARNING and REPO in failing.message


def _event(place: str) -> Event:
    return Event("d1", "issues", place, source="github")


async def test_an_event_is_for_the_source_at_its_repo(
    svc: TrackerService, source: TrackerSource, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "get_async_session", opens(svc.db))
    (listener,) = LISTENERS

    assert await listener.find(_event(REPO)) == [source.id]
    assert await listener.find(_event("acme/other")) == []


async def test_an_event_during_a_sync_causes_one_more_after_it(
    svc: TrackerService,
    source: TrackerSource,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never two at once, and what the first had already read past is not
    left for the scheduled sync: however many events, one more."""
    repo.issues = [issue(1, "Before")]
    rounds = 0

    async def during(db: AsyncSession, kept: TrackerSource) -> None:
        nonlocal rounds
        rounds += 1
        await read(db, kept)
        if rounds == 1:
            repo.issues = [issue(1, "After", day=2)]
            for _ in range(3):
                with pytest.raises(SyncUnderWayError, match=REPO):
                    await _sync(svc, source)

    read = syncing._read
    monkeypatch.setattr(syncing, "_read", during)
    await _sync(svc, source)

    assert rounds == 2
    assert await _titles(svc) == {"1": "After"}
    await _sync(svc, source)  # and it is free again
    assert rounds == 3


async def test_a_sync_that_fails_lets_go_of_its_source(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    repo.refuse = 401
    for _ in range(2):
        with pytest.raises(SyncFailedError):
            await _sync(svc, source)


async def test_a_sync_stopped_midway_leaves_its_source_to_the_next(
    svc: TrackerService,
    source: TrackerSource,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A deploy cancels it, and the run that takes over is not refused."""

    async def stopped(*_: object) -> None:
        raise asyncio.CancelledError

    with monkeypatch.context() as during:
        during.setattr(syncing, "_read", stopped)
        with pytest.raises(asyncio.CancelledError):
            await _sync(svc, source)
    await _sync(svc, source)
    assert source.synced_at


async def test_a_source_is_read_as_it_is_now(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    """Changed by another process since it was loaded, as by a sync that
    failed just before: its error does not outlive one that worked."""
    await svc.db.execute(
        update(TrackerSource).values(error="refused"),
        execution_options={"synchronize_session": False},
    )
    await svc.db.commit()
    assert source.error is None
    await _sync(svc, source)
    await svc.db.refresh(source)
    assert source.error is None


async def test_a_sync_that_was_killed_holds_its_source_a_few_minutes(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    await being_read(svc.db)
    with pytest.raises(SyncUnderWayError):
        await _sync(svc, source)
    source.syncing_until = utcnow() - timedelta(seconds=1)
    await svc.db.commit()
    await _sync(svc, source)
    assert source.synced_at


async def test_a_sync_is_announced_so_an_open_page_reads_it(
    svc: TrackerService, source: TrackerSource, repo: FakeRepo
) -> None:
    assert SYNCED in await announced(_sync(svc, source))
    repo.refuse = 401

    async def fails() -> None:
        with pytest.raises(SyncFailedError):
            await _sync(svc, source)

    assert SYNCED in await announced(fails())
