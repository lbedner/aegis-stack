"""``meetings pages``: the pages her tile shows in a call between answers,
from the terminal. Made here, a page has no owner, the way a project
without auth keeps everything; with no ``--meeting``, a choice is the
default, for every meeting that chose none."""

from typing import Annotated

from pydantic import ValidationError
from rich.table import Table
import typer

from app.cli import theme
from app.core.db import get_async_session
from app.core.figures import misfit
from app.core.formatting import counted
from app.services.meetings.service import (
    BOARDS,
    PAGE_SECONDS,
    MeetingNotFoundError,
    PageIn,
    PageNotFoundError,
    PageRefusedError,
    PagesService,
    StepsIn,
    choice_line,
    page_kind,
)

pages_app = typer.Typer(help="The pages her tile shows in a call between answers.")
console = theme.console()

Meeting = Annotated[
    int | None,
    typer.Option("--meeting", "-m", help="A meeting's id; none: the default"),
]
Text = Annotated[
    str, typer.Option("--text", "-t", help="What it says, or asks with --ask")
]
Ask = Annotated[bool, typer.Option("--ask", help="Its text is a question for her")]
Every = Annotated[
    int,
    typer.Option(
        "--every", min=0, help="Seconds until asked again, 60 or more; 0: each round"
    ),
]
BoardOption = Annotated[
    str,
    typer.Option("--board", help=f"Draw figures in place of text: {', '.join(BOARDS)}"),
]


@pages_app.command("list")
async def list_pages() -> None:
    """Every page, and which pages each meeting (and the default) shows."""
    async with get_async_session() as session:
        svc = PagesService(session, None)
        pages, choices = await svc.pages(), await svc.choices()
        shown = await svc.in_choices(choices)
    table = Table(title="Pages")
    for column in ("ID", "Title", "Kind", "Text"):
        table.add_column(column)
    for page in pages:
        table.add_row(str(page.id), page.title, page_kind(page), page.text)
    console.print(table)
    for choice in choices:
        console.print(choice_line(choice, shown))


@pages_app.command()
async def add(
    title: str = typer.Argument(..., help="What the page is called"),
    text: Text = "",
    ask: Ask = False,
    every: Every = 0,
    board: BoardOption = "",
) -> None:
    """Make a page: text, with --ask her answer to it, or a board."""
    page = _page(title, text, ask, every, board)
    async with get_async_session() as session:
        try:
            made = await PagesService(session, None).add(page)
        except PageRefusedError as exc:
            theme.fail(str(exc))
    theme.good(f"Page {made.id}: {made.title}")


@pages_app.command()
async def edit(
    page_id: int = typer.Argument(..., help="The page's id"),
    title: str = typer.Option(..., "--title", help="What the page is called"),
    text: Text = "",
    ask: Ask = False,
    every: Every = 0,
    board: BoardOption = "",
) -> None:
    """Change a page: what is not given is as in ``add``."""
    page = _page(title, text, ask, every, board)
    async with get_async_session() as session:
        try:
            made = await PagesService(session, None).edit(page_id, page)
        except (PageNotFoundError, PageRefusedError) as exc:
            theme.fail(str(exc))
    theme.good(f"Page {made.id}: {made.title}")


@pages_app.command()
async def preview(page_id: int = typer.Argument(..., help="The page's id")) -> None:
    """What her tile would draw for a page now."""
    async with get_async_session() as session:
        try:
            shown = await PagesService(session, None).preview(page_id)
        except PageNotFoundError as exc:
            theme.fail(str(exc))
    console.print(shown.title, style="bold")
    if shown.text:
        console.print(shown.text)
    if (board := shown.board) is None:
        return
    for stat in board.stats:
        console.print(f"{stat.label}: {stat.value} (was {stat.was})")
    for row in board.rows:
        console.print(f"{row.label} by week: {' '.join(map(str, row.values))}")
    for step in board.steps:
        stand = ", ".join(f"{p.count} {p.label}" for p in step.parts)
        console.print(f"{step.label}: {stand}")
    if board.note:
        console.print(board.note)


@pages_app.command()
async def send(
    page_id: int = typer.Argument(..., help="The steps page's id"),
    file: typer.FileText = typer.Argument("-", help="Its figures as JSON; -: stdin"),
) -> None:
    """Send a steps page the figures it draws, in place of the last."""
    try:
        figures = StepsIn.model_validate_json(file.read())
    except ValidationError as exc:
        theme.fail(misfit(exc, StepsIn))
    async with get_async_session() as session:
        try:
            page = await PagesService(session, None).send(page_id, figures)
        except (PageNotFoundError, PageRefusedError) as exc:
            theme.fail(str(exc))
    theme.good(f"Page {page.id}: {counted(len(figures.steps), 'step')}")


@pages_app.command()
async def remove(page_id: int = typer.Argument(..., help="The page's id")) -> None:
    """Remove a page, from every meeting that shows it too."""
    async with get_async_session() as session:
        try:
            await PagesService(session, None).remove(page_id)
        except PageNotFoundError as exc:
            theme.fail(str(exc))
    theme.good(f"Page {page_id} removed")


@pages_app.command()
async def show(
    page_ids: list[int] = typer.Argument(..., help="The pages, in turn"),
    meeting: Meeting = None,
    seconds: int = typer.Option(PAGE_SECONDS, "--seconds", "-s", help="Each page's"),
) -> None:
    """Show these pages in turn (one is held still)."""
    await _choose(meeting, page_ids, seconds)


@pages_app.command()
async def stop(meeting: Meeting = None) -> None:
    """Show no pages (with no meeting: none by default either)."""
    await _choose(meeting, [], PAGE_SECONDS)


@pages_app.command()
async def reset(meeting: Meeting = None) -> None:
    """Take back a meeting's choice (it shows the default again), or the
    default's."""
    async with get_async_session() as session:
        await PagesService(session, None).clear(meeting)
    theme.good("Default again" if meeting is not None else "No default")


def _page(title: str, text: str, ask: bool, every: int, board: str) -> PageIn:
    """The options as a page, or the command failed saying which is wrong."""
    try:
        return PageIn(
            title=title, text=text, asks=ask, every_seconds=every, board=board
        )
    except ValidationError:
        theme.fail(f"No board called {board}: there is {', '.join(BOARDS)}")


async def _choose(meeting: int | None, page_ids: list[int], seconds: int) -> None:
    async with get_async_session() as session:
        svc = PagesService(session, None)
        try:
            choice = await svc.choose(meeting, page_ids, seconds)
        except (PageNotFoundError, MeetingNotFoundError) as exc:
            theme.fail(str(exc))
        shown = await svc.in_choices([choice])
    theme.good(choice_line(choice, shown))
