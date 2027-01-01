"""``meetings pages``: her pages from the terminal, made with no owner
(as the terminal makes everything), and which a meeting, or by default
every meeting, shows. The commands are awaited as they are: the harness
runs its own loop, and these share the test's database."""

import json
from pathlib import Path

import click
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cli import meeting_pages as cli
from app.services.meetings.service import (
    PageIn,
    PagesService,
    choice_line,
    page_kind,
)
from tests._meetings import a_meeting, a_step
from tests._session import opens


@pytest.fixture(autouse=True)
def _session(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "get_async_session", opens(async_db_session))


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_pages_are_made_shown_and_stopped_from_the_terminal(
    async_db_session: AsyncSession,
) -> None:
    meeting = await a_meeting(async_db_session)
    svc = PagesService(async_db_session, None)

    await cli.add("Top bugs", text="Login loops", ask=False, every=0, board="")
    await cli.add("Goals", text="", ask=True, every=600, board="")
    bugs, goals = [p.id for p in await svc.pages()]
    assert [page_kind(p) for p in await svc.pages()] == [
        "Text",
        "Question, every 10m",
    ]
    await cli.show([bugs], meeting=None, seconds=15)  # type: ignore[list-item]
    await cli.show([bugs, goals], meeting=meeting, seconds=20)  # type: ignore[list-item]
    lines = [choice_line(c, await svc.pages()) for c in await svc.choices()]
    with pytest.raises(click.exceptions.Exit):
        await cli.show([99], meeting=None, seconds=15)
    await cli.remove(goals)  # type: ignore[arg-type]
    await cli.stop(meeting=meeting)

    assert lines == [
        "Default: Top bugs",
        f"Meeting {meeting}: Top bugs, Goals, every 20s",
    ]
    assert [p.title for p in await svc.pages()] == ["Top bugs"]
    stopped = await svc.choice(meeting)
    assert stopped is not None and stopped.page_ids == []
    assert choice_line(stopped, []) == f"Meeting {meeting}: no pages"


@pytest.mark.queryspy(threshold=3)  # the save's title check, then ours
async def test_a_bugs_board_is_made_from_the_terminal(
    async_db_session: AsyncSession,
) -> None:
    pytest.importorskip("app.services.tracker")

    await cli.add("Bugs", text="", ask=False, every=0, board="bugs")
    with pytest.raises(click.exceptions.Exit):
        await cli.add("Stars", text="", ask=False, every=0, board="stars")

    pages = await PagesService(async_db_session, None).pages()
    assert [page_kind(p) for p in pages] == ["Bugs board"]


async def test_a_page_is_previewed_from_the_terminal(
    async_db_session: AsyncSession, capsys: pytest.CaptureFixture[str]
) -> None:
    svc = PagesService(async_db_session, None)
    made = await svc.add(PageIn(title="Goals", text="Ship pages"))

    await cli.preview(made.id)  # type: ignore[arg-type]

    assert "Ship pages" in capsys.readouterr().out


@pytest.mark.queryspy(allow_n_plus_one=True)  # one flow, read back after each step
async def test_a_steps_page_is_sent_its_figures_from_a_file(
    async_db_session: AsyncSession, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    await cli.add("Onboarding", text="", ask=False, every=0, board="steps")
    (page,) = await PagesService(async_db_session, None).pages()
    figures, wrong = tmp_path / "figures.json", tmp_path / "wrong.json"
    figures.write_text(json.dumps({"steps": [a_step(done=51, waiting=16)]}))
    wrong.write_text("{}")

    with figures.open() as file:
        await cli.send(page.id, file)  # type: ignore[arg-type]
    with wrong.open() as file, pytest.raises(click.exceptions.Exit):
        await cli.send(page.id, file)  # type: ignore[arg-type]
    await cli.preview(page.id)  # type: ignore[arg-type]

    assert "Logged in: 51 done, 16 waiting" in capsys.readouterr().out
