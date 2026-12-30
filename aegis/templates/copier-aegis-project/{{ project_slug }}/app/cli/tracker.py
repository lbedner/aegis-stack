"""``tracker``: the places work is tracked, what they hold and changes to it,
from the terminal."""

from typing import Any, get_args

from rich.markup import escape
from rich.table import Table
import typer

from app.cli import theme
from app.cli.changes_cli import decide, show
from app.core.db import get_async_session
from app.core.formatting import counted, format_relative_time, refusals
from app.services import change_queue
from app.services.tracker.service import (
    CLOSE_ITEM,
    COMMENT,
    EDIT_MILESTONE,
    ITEMS,
    MOST_ITEMS,
    MOVE_ITEM,
    NEW_ITEM,
    NEW_MILESTONE,
    SourceConfiguredError,
    SourceNameError,
    SourceNotFoundError,
    State,
    SyncFailedError,
    SyncUnderWayError,
    TrackerService,
)

app = typer.Typer(help="Work tracked elsewhere (GitHub Issues), kept here.")
console = theme.console()


def _state(value: str | None) -> State | None:
    if value is not None and value not in get_args(State):
        raise typer.BadParameter("open or closed")
    return value  # type: ignore[return-value]


STATE = typer.Option(None, "--state", help="open or closed")
SOURCE = typer.Option(None, "--source", "-s", help="One source, by id")


@app.command()
async def sources() -> None:
    """Each source, when it last synced and why it last failed."""
    async with get_async_session() as session:
        rows = await TrackerService(session).sources()
    table = Table(title="Sources")
    for column in ("ID", "Provider", "Where", "Last sync", "Error"):
        table.add_column(column)
    for s in rows:
        synced = format_relative_time(s.synced_at)
        table.add_row(str(s.id), s.provider, s.location, synced, s.error or "")
    console.print(table)


@app.command()
async def counts() -> None:
    """How much is kept here, pull requests left out."""
    async with get_async_session() as session:
        held = await TrackerService(session).counts()
    console.print(
        f"{counted(held.sources, 'source')}, {counted(held.milestones, 'milestone')}, "
        f"{held.open_items:,} open and {held.closed_items:,} closed items"
    )


@app.command()
async def add(
    location: str = typer.Argument(..., help="Where, e.g. owner/repo"),
    provider: str = typer.Option("github", "--provider"),
) -> None:
    """Keep a source in sync."""
    async with get_async_session() as session:
        try:
            source = await TrackerService(session).add_source(provider, location)
        except SourceNameError as error:
            theme.fail(str(error))
    console.print(f"Source {source.id} added. Read it now: tracker sync {source.id}")


@app.command()
async def remove(source_id: int) -> None:
    """Stop keeping a source, and drop what it held here."""
    async with get_async_session() as session:
        try:
            await TrackerService(session).remove_source(source_id)
        except (SourceNotFoundError, SourceConfiguredError) as error:
            theme.fail(str(error))
    console.print(f"Source {source_id} removed.")


@app.command()
async def sync(
    source_id: int | None = typer.Argument(None, help="One source; all when left out"),
) -> None:
    """Read a source again now, or every one."""
    failed = False
    async with get_async_session() as session:
        svc = TrackerService(session)
        found = (
            [s.id for s in await svc.sources()] if source_id is None else [source_id]
        )
        for each in found:
            try:
                source = await svc.sync(each)  # type: ignore[arg-type]
            except SyncUnderWayError as error:
                console.print(str(error))
            except (SourceNotFoundError, SyncFailedError) as error:
                failed = True
                theme.bad(str(error))
            else:
                console.print(f"{source.location} is up to date.")
    if not found:
        console.print("[dim]No sources: add one (tracker add owner/repo).[/dim]")
    if failed:
        raise typer.Exit(1)


@app.command()
async def milestones(source: int | None = SOURCE, state: str | None = STATE) -> None:
    """Milestones, the soonest due first."""
    async with get_async_session(read_only=True) as session:
        rows = await TrackerService(session).milestones(source, _state(state))
    table = Table(title="Milestones")
    for column in ("Key", "Title", "State", "Due", "Open", "Closed"):
        table.add_column(column)
    for m in rows:
        due = m.due_on.isoformat() if m.due_on else ""
        table.add_row(
            m.key, escape(m.title), m.state, due, str(m.open_items), str(m.closed_items)
        )
    console.print(table)


@app.command()
async def items(
    text: str | None = typer.Argument(None, help="Words in a title or a body"),
    source: int | None = SOURCE,
    state: str | None = STATE,
    milestone: str | None = typer.Option(None, "--milestone", "-m", help="Its key"),
    label: str | None = typer.Option(None, "--label", "-l"),
    assignee: str | None = typer.Option(None, "--assignee", "-a"),
    pull_requests: bool = typer.Option(False, "--pull-requests"),
    limit: int = typer.Option(ITEMS, "--limit", "-n", min=1, max=MOST_ITEMS),
    offset: int = typer.Option(0, "--offset", min=0, help="Pass over this many"),
) -> None:
    """Items, the last changed first."""
    async with get_async_session(read_only=True) as session:
        rows = await TrackerService(session).items(
            source_id=source,
            state=_state(state),
            milestone=milestone,
            label=label,
            assignee=assignee,
            text=text,
            pull_requests=pull_requests,
            limit=limit,
            offset=offset,
        )
    table = Table(title=f"{len(rows)} items")
    for column in ("Key", "State", "Changed", "Labels", "Title"):
        table.add_column(column)
    for i in rows:
        changed = format_relative_time(i.updated_at)
        labels = escape(", ".join(i.labels))
        table.add_row(i.key, i.state, changed, labels, escape(i.title))
    console.print(table)


@app.command()
async def item(
    source_id: int = typer.Argument(..., help="Its source, by id"),
    number: int = typer.Argument(..., help="Its number on GitHub"),
) -> None:
    """One issue or pull request, with its body."""
    async with get_async_session(read_only=True) as session:
        found = await TrackerService(session).item(source_id, number)
    if found is None:
        theme.fail(f"No item {number} in source {source_id}")
    # A stranger's text: printed as typed, never read as markup.
    for line in (f"#{found.key} {found.title}", f"{found.state}  {found.url}"):
        console.print(line, markup=False)
    console.print(found.body or "No description.", markup=False)


WHERE = typer.Argument(..., help="Where, e.g. owner/repo")
NUMBER = typer.Argument(..., help="The item's number")
TEXT = typer.Option(None, "--body", "-b", help="Its text, in Markdown")
DUE = "YYYY-MM-DD"
YES = typer.Option(False, "--yes", "-y", help="Make it without asking")


async def _change(kind: str, yes: bool, **payload: Any) -> None:
    """File a change's card, show it, and make it once it is approved here;
    turned down, it is rejected."""
    async with get_async_session() as session:
        try:
            row = await change_queue.propose(session, kind, payload, owner_user_id=None)
        except ValueError as error:
            theme.fail("\n".join(refusals(error)))
        card = await change_queue.card(session, row)
        await session.commit()
    # Asked with no session open: one would hold every other writer up.
    if not yes:
        show(card)
        try:
            yes = typer.confirm(f"Make this change at {payload['source']}?")
        except typer.Abort:  # Ctrl-C is a no: leave no card waiting
            yes = False
    await decide(card.id, approve=yes)


@app.command()
async def new(
    source: str = WHERE,
    title: str = typer.Argument(..., help="Its title"),
    body: str | None = TEXT,
    milestone: str | None = typer.Option(None, "--milestone", "-m", help="Its number"),
    yes: bool = YES,
) -> None:
    """Open an item (an issue, on GitHub)."""
    await _change(
        NEW_ITEM, yes, source=source, title=title, body=body, milestone=milestone
    )


@app.command()
async def move(
    source: str = WHERE,
    item: str = NUMBER,
    milestone: str | None = typer.Argument(None, help="To; none takes it out of any"),
    yes: bool = YES,
) -> None:
    """Put an item in another milestone, or out of any."""
    await _change(MOVE_ITEM, yes, source=source, item=item, milestone=milestone)


@app.command()
async def comment(
    source: str = WHERE,
    item: str = NUMBER,
    body: str = typer.Argument(..., help="The comment, in Markdown"),
    yes: bool = YES,
) -> None:
    """Comment on an item."""
    await _change(COMMENT, yes, source=source, item=item, body=body)


@app.command()
async def close(source: str = WHERE, item: str = NUMBER, yes: bool = YES) -> None:
    """Close an item whose work is done."""
    await _change(CLOSE_ITEM, yes, source=source, item=item)


@app.command()
async def new_milestone(
    source: str = WHERE,
    title: str = typer.Argument(..., help="Its title"),
    description: str | None = typer.Option(None, "--description"),
    due: str | None = typer.Option(None, "--due", help=DUE),
    yes: bool = YES,
) -> None:
    """Open a milestone, for items to go under."""
    await _change(
        NEW_MILESTONE,
        yes,
        source=source,
        title=title,
        description=description,
        due_on=due,
    )


@app.command()
async def edit_milestone(
    source: str = WHERE,
    milestone: str = typer.Argument(..., help="Its number"),
    title: str | None = typer.Option(None, "--title"),
    description: str | None = typer.Option(None, "--description"),
    due: str | None = typer.Option(None, "--due", help=f"{DUE}, or '' for none"),
    yes: bool = YES,
) -> None:
    """Change a milestone's title, description or due date."""
    await _change(
        EDIT_MILESTONE,
        yes,
        source=source,
        milestone=milestone,
        title=title,
        description=description,
        due_on=due,
    )
