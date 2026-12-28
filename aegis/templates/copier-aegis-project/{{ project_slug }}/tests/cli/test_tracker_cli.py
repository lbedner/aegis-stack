"""``tracker`` in the terminal, over its own session."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import typer

from app.cli import tracker
from app.services.tracker.service import TrackerService
from tests._session import opens
from tests._tracker import REPO, FakeRepo, issue, milestone

# Each test syncs and reads back.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession) -> FakeRepo:
    monkeypatch.setattr(tracker, "get_async_session", opens(async_db_session))
    return FakeRepo(monkeypatch, named=REPO)


async def test_a_repo_the_settings_name_is_synced_and_listed(
    repo: FakeRepo, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.milestones = [milestone(7, "Launch")]
    repo.issues = [issue(1, "Broken")]
    await tracker.sync(None)
    await tracker.milestones(None, None)
    await tracker.items(
        None, None, "open", None, None, None, pull_requests=False, limit=5, offset=0
    )
    said = capsys.readouterr().out
    assert f"{REPO} is up to date" in said
    assert "Launch" in said and "Broken" in said


async def test_one_item_is_read_as_it_was_typed(
    repo: FakeRepo,
    async_db_session: AsyncSession,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # What a terminal takes for markup, which a stranger may write.
    repo.issues = [issue(1, "Broken [/link]", body="[red]It fails[/nope]")]
    await tracker.sync(None)
    await tracker.counts()
    await tracker.items(
        None, None, None, None, None, None, pull_requests=False, limit=5, offset=0
    )
    said = capsys.readouterr().out
    assert "1 open" in said and "Broken [/link]" in said
    (source,) = await TrackerService(async_db_session).sources()
    assert source.id is not None
    await tracker.item(source.id, 1)
    said = capsys.readouterr().out
    assert "Broken [/link]" in said and "[red]It fails[/nope]" in said
    with pytest.raises(typer.Exit):
        await tracker.item(source.id, 2)


async def test_a_failed_sync_says_why_and_exits_1(
    repo: FakeRepo, capsys: pytest.CaptureFixture[str]
) -> None:
    repo.refuse = 401
    with pytest.raises(typer.Exit) as left:
        await tracker.sync(None)
    assert left.value.exit_code == 1
    assert "refused" in capsys.readouterr().out


async def test_what_is_no_repo_is_refused(repo: FakeRepo) -> None:
    with pytest.raises(typer.Exit):
        await tracker.add("nonsense", "github")
