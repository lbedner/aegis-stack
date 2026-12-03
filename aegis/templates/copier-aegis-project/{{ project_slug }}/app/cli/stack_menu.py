"""``stack-menu``: making a new Aegis stack from this one's shell, as the
``stack_menu`` tool answers (``app.services.system.stack_menu``): what
``aegis init`` offers (``show``), and a selection checked into the command
that builds it (``check``). JSON, for a program or a coding agent."""

from typing import Annotated

import typer

from app.core.tools import result_json
from app.services.system import stack_menu

app = typer.Typer(
    name="stack-menu",
    help="What a new Aegis stack can be made of, and a selection checked.",
    no_args_is_help=True,
)


@app.command("show", help="The menu in brief, or one part whole (show ai).")
def show(part: Annotated[str | None, typer.Argument()] = None) -> None:
    if part is None:
        typer.echo(result_json(stack_menu.menu()))
        return
    try:
        typer.echo(result_json(stack_menu.part_named(part)))
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from None


@app.command(
    "check",
    help="A selection as aegis init takes it: its command, or the rules it breaks.",
)
def check(
    components: Annotated[
        str | None, typer.Option("--components", "-c", help="As init takes them.")
    ] = None,
    services: Annotated[
        str | None, typer.Option("--services", "-s", help="As init takes them.")
    ] = None,
    blueprint: Annotated[
        str | None, typer.Option("--blueprint", "-b", help="A named starting point.")
    ] = None,
    python_version: Annotated[
        str | None, typer.Option("--python-version", help="One the menu lists.")
    ] = None,
    name: Annotated[
        str, typer.Option("--name", "-n", help="The new project's name.")
    ] = stack_menu.DEFAULT_NAME,
) -> None:
    found = stack_menu.check(components, services, blueprint, python_version, name)
    typer.echo(result_json(found))
    if isinstance(found, stack_menu.Blocked):
        raise typer.Exit(1)
