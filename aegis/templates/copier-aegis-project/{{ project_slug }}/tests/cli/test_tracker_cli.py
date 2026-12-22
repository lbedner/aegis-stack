"""``tracker`` in the terminal, over its own session."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import typer

from app.cli import tracker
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
        None, None, "open", None, None, None, pull_requests=False, limit=5
    )
    said = capsys.readouterr().out
    assert f"{REPO} is up to date" in said
    assert "Launch" in said and "Broken" in said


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
