"""GitHub kept in the tracker's tables (#1919): all of it once, then only
what changed, never losing what a cut-short or failed read did not see."""

from datetime import date, datetime

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import github
from app.core.config import settings
from app.services.system.models import ComponentStatusType
from app.services.tracker import jobs
from app.services.tracker.adapters import github as adapter
from app.services.tracker.health import check_tracker_service_health
from app.services.tracker.models import TrackerSource
from app.services.tracker.service import SyncFailedError, TrackerService
from tests._session import opens
from tests._tracker import REPO, STAMP, FakeRepo, issue, milestone

# Each test syncs more than once to see what changes between runs.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch) -> FakeRepo:
    return FakeRepo(monkeypatch)


async def _source(db: AsyncSession, owner: int | None = None) -> TrackerSource:
    return await TrackerService(db).add_source("github", REPO, owner_user_id=owner)


async def _titles(db: AsyncSession) -> dict[str, str]:
    found = await TrackerService(db).items(pull_requests=True)
    return {item.key: item.title for item in found}


async def test_the_first_sync_takes_everything(
    async_db_session: AsyncSession, repo: FakeRepo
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
    svc = TrackerService(async_db_session)
    source = await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]

    (launch,) = await svc.milestones()
    assert (launch.key, launch.title, launch.due_on) == (
        "7",
        "Launch",
        date(2026, 12, 31),
    )
    assert (launch.open_items, launch.closed_items) == (3, 1)
    items = {i.key: i for i in await svc.items(pull_requests=True)}
    assert set(items) == {"1", "2", "3"}
    assert (items["1"].labels, items["1"].assignees) == (["bug"], ["ada"])
    assert (
        items["1"].milestone_key == "7" and items["1"].body == "About Login is broken"
    )
    assert items["1"].author == "ada"
    assert items["2"].closed_at == datetime(2026, 12, 3, 9)
    assert items["2"].parent_key == "1"
    assert items["2"].extra == {"state_reason": "completed"}
    assert items["3"].pull_request and not items["1"].pull_request
    assert source.synced_at is not None and source.error is None


async def test_after_that_only_what_changed_is_asked_for(
    async_db_session: AsyncSession, repo: FakeRepo
) -> None:
    repo.issues = [issue(1, "Old", day=1), issue(2, "Newer", day=2)]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]
    repo.issues[0] = issue(1, "Renamed", day=5, state="closed")
    await svc.sync(source.id)  # type: ignore[arg-type]

    assert repo.asked_for("issues")[-1].url.params["since"] == STAMP.format(day=2)
    assert await _titles(async_db_session) == {"1": "Renamed", "2": "Newer"}


async def test_nothing_changed_costs_a_304_and_writes_nothing(
    async_db_session: AsyncSession, repo: FakeRepo
) -> None:
    repo.milestones = [milestone(7, "Launch")]
    repo.issues = [issue(1, "Old")]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    for _ in range(3):
        await svc.sync(source.id)  # type: ignore[arg-type]

    for what in ("milestones", "issues"):
        assert "if-none-match" in repo.asked_for(what)[-1].headers
    assert await _titles(async_db_session) == {"1": "Old"}
    assert [m.key for m in await svc.milestones()] == ["7"]


async def test_a_sync_cut_short_carries_on_from_where_it_got_to(
    async_db_session: AsyncSession,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(adapter, "MOST_PAGES", 2)
    repo.per_page = 2
    repo.issues = [issue(n, f"Issue {n}", day=n) for n in range(1, 8)]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)

    await svc.sync(source.id)  # type: ignore[arg-type]
    assert set(await _titles(async_db_session)) == {"1", "2", "3", "4"}
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert set(await _titles(async_db_session)) == {str(n) for n in range(1, 8)}


async def test_a_read_that_fails_partway_keeps_what_it_read(
    async_db_session: AsyncSession, repo: FakeRepo
) -> None:
    """Or a large repo that always fails somewhere would never be taken in."""
    repo.per_page = 2
    repo.issues = [issue(n, f"Issue {n}", day=n) for n in range(1, 8)]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    # The milestones, two pages of issues, then nothing more.
    repo.refuse, repo.refuse_after = 500, 3
    with pytest.raises(SyncFailedError):
        await svc.sync(source.id)  # type: ignore[arg-type]
    assert set(await _titles(async_db_session)) == {"1", "2", "3", "4"}
    assert source.synced_at is None

    repo.refuse = None
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert repo.asked_for("issues")[3].url.params["since"] == STAMP.format(day=4)
    assert set(await _titles(async_db_session)) == {str(n) for n in range(1, 8)}


async def test_an_item_read_twice_in_one_sync_is_kept_as_last_seen(
    async_db_session: AsyncSession, repo: FakeRepo
) -> None:
    """Changed while its list was being read, it is on two pages."""
    repo.issues = [issue(1, "Before", day=1), issue(1, "After", day=2)]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]

    assert await _titles(async_db_session) == {"1": "After"}


async def test_a_milestone_gone_from_github_goes_only_when_all_were_read(
    async_db_session: AsyncSession,
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo.per_page = 1
    repo.milestones = [milestone(n, f"M{n}") for n in (1, 2, 3)]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]
    # The first page never changes: its 304 would hide the rest.
    del repo.milestones[1]

    monkeypatch.setattr(adapter, "MOST_PAGES", 1)
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert {m.key for m in await svc.milestones()} == {"1", "2", "3"}
    monkeypatch.setattr(adapter, "MOST_PAGES", 9)
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert {m.key for m in await svc.milestones()} == {"1", "3"}


@pytest.mark.parametrize(
    ("status", "says"), [(401, "refused"), (404, REPO), (500, "500")]
)
async def test_a_failure_is_kept_on_the_source_with_the_last_good_copy(
    async_db_session: AsyncSession, repo: FakeRepo, status: int, says: str
) -> None:
    repo.issues = [issue(1, "Kept")]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]
    good = source.synced_at
    repo.refuse = status

    with pytest.raises(SyncFailedError, match=says):
        await svc.sync(source.id)  # type: ignore[arg-type]
    assert says in (source.error or "") and source.synced_at == good
    assert await _titles(async_db_session) == {"1": "Kept"}

    repo.refuse = None
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert source.error is None


async def test_the_owners_connected_account_reads_it_else_the_pasted_token(
    async_db_session: AsyncSession, repo: FakeRepo
) -> None:
    svc = TrackerService(async_db_session)
    await github.keep_connected(7, "theirs", "ada@example.com")
    source = await _source(async_db_session, owner=7)
    # Added again by someone with no account connected: still read as 7.
    await _source(async_db_session, owner=8)
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert set(repo.tokens) == {"theirs"}

    repo.asked.clear()
    await github.forget_connected(7, "ada@example.com")
    await svc.sync(source.id)  # type: ignore[arg-type]
    assert set(repo.tokens) == {"pasted"}

    repo.store.values.clear()
    with pytest.raises(SyncFailedError, match="TRACKER_GITHUB_TOKEN"):
        await svc.sync(source.id)  # type: ignore[arg-type]


async def test_the_scheduled_sync_takes_up_the_repos_the_settings_name(
    async_db_session: AsyncSession, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "TRACKER_GITHUB_REPOS", f"{REPO}, not-a-repo,{REPO}")
    monkeypatch.setattr(jobs, "get_async_session", opens(async_db_session))
    repo.issues = [issue(1, "Found")]

    ids = await jobs.sync_tracker_job()
    assert len(ids) == 1 and await jobs.sync_tracker_job() == ids
    await jobs.sync_tracker_for(ids[0])
    assert await _titles(async_db_session) == {"1": "Found"}
    # Removed since it was queued: nothing to do.
    await jobs.sync_tracker_for(0)


async def test_health_says_what_is_kept_and_what_fails(
    async_db_session: AsyncSession, repo: FakeRepo, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.services.tracker.health.get_async_session", opens(async_db_session)
    )
    assert (await check_tracker_service_health()).status is ComponentStatusType.INFO

    repo.issues = [issue(1, "One")]
    svc, source = TrackerService(async_db_session), await _source(async_db_session)
    await svc.sync(source.id)  # type: ignore[arg-type]
    healthy = await check_tracker_service_health()
    assert healthy.status is ComponentStatusType.HEALTHY
    assert (healthy.metadata["sources"], healthy.metadata["open_items"]) == (1, 1)

    repo.refuse = 401
    with pytest.raises(SyncFailedError):
        await svc.sync(source.id)  # type: ignore[arg-type]
    failing = await check_tracker_service_health()
    assert failing.status is ComponentStatusType.WARNING and REPO in failing.message
