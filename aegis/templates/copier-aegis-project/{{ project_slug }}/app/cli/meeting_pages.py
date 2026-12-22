"""``meetings pages``: the pages her tile shows in a call between answers,
from the terminal. Made here, a page has no owner, the way a project
without auth keeps everything; with no ``--meeting``, a choice is the
default, for every meeting that chose none."""

from typing import Annotated

from rich.table import Table
import typer

from app.cli import theme
from app.core.db import get_async_session
from app.services.meetings.service import (
    PAGE_SECONDS,
    MeetingNotFoundError,
    PageIn,
    PageNotFoundError,
    PagesService,
    PageTitleError,
    choice_line,
    page_kind,
)

app = typer.Typer(help="The pages her tile shows in a call between answers.")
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


@app.command("list")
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


@app.command()
async def add(
    title: str = typer.Argument(..., help="What the page is called"),
    text: Text = "",
    ask: Ask = False,
    every: Every = 0,
) -> None:
    """Make a page: text, or with --ask, her answer to it."""
    page = PageIn(title=title, text=text, asks=ask, every_seconds=every)
    async with get_async_session() as session:
        try:
            made = await PagesService(session, None).add(page)
        except PageTitleError as exc:
            theme.fail(str(exc))
    theme.good(f"Page {made.id}: {made.title}")


@app.command()
async def edit(
    page_id: int = typer.Argument(..., help="The page's id"),
    title: str = typer.Option(..., "--title", help="What the page is called"),
    text: Text = "",
    ask: Ask = False,
    every: Every = 0,
) -> None:
    """Change a page: what is not given is as in ``add``."""
    page = PageIn(title=title, text=text, asks=ask, every_seconds=every)
    async with get_async_session() as session:
        try:
            made = await PagesService(session, None).edit(page_id, page)
        except (PageNotFoundError, PageTitleError) as exc:
            theme.fail(str(exc))
    theme.good(f"Page {made.id}: {made.title}")


@app.command()
async def remove(page_id: int = typer.Argument(..., help="The page's id")) -> None:
    """Remove a page, from every meeting that shows it too."""
    async with get_async_session() as session:
        try:
            await PagesService(session, None).remove(page_id)
        except PageNotFoundError as exc:
            theme.fail(str(exc))
    theme.good(f"Page {page_id} removed")


@app.command()
async def show(
    page_ids: list[int] = typer.Argument(..., help="The pages, in turn"),
    meeting: Meeting = None,
    seconds: int = typer.Option(PAGE_SECONDS, "--seconds", "-s", help="Each page's"),
) -> None:
    """Show these pages in turn (one is held still)."""
    await _choose(meeting, page_ids, seconds)


@app.command()
async def stop(meeting: Meeting = None) -> None:
    """Show no pages (with no meeting: none by default either)."""
    await _choose(meeting, [], PAGE_SECONDS)


@app.command()
async def reset(meeting: Meeting = None) -> None:
    """Take back a meeting's choice (it shows the default again), or the
    default's."""
    async with get_async_session() as session:
        await PagesService(session, None).clear(meeting)
    theme.good("Default again" if meeting is not None else "No default")


async def _choose(meeting: int | None, page_ids: list[int], seconds: int) -> None:
    async with get_async_session() as session:
        svc = PagesService(session, None)
        try:
            choice = await svc.choose(meeting, page_ids, seconds)
        except (PageNotFoundError, MeetingNotFoundError) as exc:
            theme.fail(str(exc))
        shown = await svc.in_choices([choice])
    theme.good(choice_line(choice, shown))
