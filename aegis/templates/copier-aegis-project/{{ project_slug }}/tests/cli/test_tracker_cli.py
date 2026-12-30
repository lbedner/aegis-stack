"""``tracker`` in the terminal, over its own session."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession
import typer

from app.cli import changes_cli, tracker
from app.services import change_queue
from app.services.tracker.service import TrackerService
from tests._session import opens
from tests._tracker import REPO, FakeRepo, being_read, issue, milestone

# Each test syncs and reads back.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def repo(monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession) -> FakeRepo:
    for module in (tracker, changes_cli):
        monkeypatch.setattr(module, "get_async_session", opens(async_db_session))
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


@pytest.mark.parametrize("yes", [True, False])
async def test_a_change_is_shown_then_made_only_if_they_say_so(
    repo: FakeRepo,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    yes: bool,
) -> None:
    repo.issues = [issue(1, "Broken [/link]")]
    await tracker.sync(None)
    monkeypatch.setattr(typer, "confirm", lambda _: yes)
    await tracker.comment(REPO, "1", "Seen [/it]", yes=False)
    said = capsys.readouterr().out
    assert "Broken [/link]" in said and "Seen [/it]" in said
    assert ("approved" if yes else "rejected") in said
    assert len(repo.made) == yes


async def test_each_change_has_a_command(repo: FakeRepo) -> None:
    repo.milestones = [milestone(7, "Launch")]
    repo.issues = [issue(1, "Broken")]
    await tracker.sync(None)
    await tracker.new(REPO, "Export", body=None, milestone="7", yes=True)
    await tracker.move(REPO, "1", None, yes=True)
    await tracker.edit_milestone(
        REPO, "7", title="Soon", description=None, due=None, yes=True
    )
    assert [path for _, path, _ in repo.made] == [
        "/issues",
        "/issues/1",
        "/milestones/7",
    ]
    with pytest.raises(typer.Exit):
        await tracker.edit_milestone(
            REPO, "7", title=None, description=None, due=None, yes=True
        )


async def test_a_milestone_is_made_and_an_item_closed(repo: FakeRepo) -> None:
    repo.issues = [issue(1, "Broken")]
    await tracker.sync(None)
    await tracker.new_milestone(
        REPO, "Search", description=None, due="2031-03-10", yes=True
    )
    await tracker.close(REPO, "1", yes=True)
    assert [(method, path) for method, path, _ in repo.made] == [
        ("POST", "/milestones"),
        ("PATCH", "/issues/1"),
    ]


async def test_a_date_that_is_none_is_refused_by_its_name(
    repo: FakeRepo, capsys: pytest.CaptureFixture[str]
) -> None:
    await tracker.sync(None)
    with pytest.raises(typer.Exit):
        await tracker.edit_milestone(
            REPO, "7", title=None, description=None, due="tomorrow", yes=True
        )
    said = capsys.readouterr().out
    assert "Due on: Input should be a valid date" in said
    assert "Literal" not in said


async def test_a_waiting_card_is_listed_and_decided(
    repo: FakeRepo,
    async_db_session: AsyncSession,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo.issues = [issue(1, "Broken")]
    await tracker.sync(None)
    row = await change_queue.propose(
        async_db_session,
        "tracker.comment",
        {"source": REPO, "item": "1", "body": "Seen"},
        owner_user_id=None,
    )
    assert row.id is not None
    await changes_cli.list_changes("pending")
    await changes_cli.show_change(row.id)
    said = capsys.readouterr().out
    assert "Broken" in said and "Comment: Seen" in said
    await changes_cli.approve(row.id)
    assert "issues/1" in capsys.readouterr().out and len(repo.made) == 1
    # Decided already, or never there: said, and nothing is sent again.
    for change_id, act in (
        (row.id, changes_cli.approve),
        (row.id, changes_cli.reject),
        (999, changes_cli.approve),
        (999, changes_cli.show_change),
    ):
        with pytest.raises(typer.Exit):
            await act(change_id)
    assert len(repo.made) == 1


async def test_a_repo_being_read_is_said_to_be(
    repo: FakeRepo, async_db_session: AsyncSession, capsys: pytest.CaptureFixture[str]
) -> None:
    await being_read(async_db_session)

    await tracker.sync(None)
    said = capsys.readouterr().out
    assert "being read now" in said and "up to date" not in said
