"""The CLI's command groups load when run (``app.cli.main.LazyGroups``):
a command imports its own group, not every group's; a listing shows them
all, in the table's order."""

from collections.abc import Iterator
from importlib.util import find_spec
import subprocess
import sys

import click
import typer

from app.cli.main import GROUPS, app
from tests._cli import invoke

# Runs ``health --help`` in a fresh interpreter and prints the other
# groups' modules it imported.
PROBE = """
import sys
from app.cli.main import GROUPS, app
try:
    app(["health", "--help"], standalone_mode=False)
except SystemExit:
    pass
print([m for g, (m, _) in GROUPS.items() if g != "health" and m in sys.modules])
"""


def test_a_command_imports_only_its_own_group() -> None:
    """``health`` never pulls in another group (the AI chat's imports were
    most of every server read's start-up)."""
    done = subprocess.run(
        [sys.executable, "-c", PROBE], capture_output=True, text=True, check=True
    )
    assert done.stdout.strip().splitlines()[-1] == "[]"


def test_the_listing_shows_the_groups_this_stack_has_in_order() -> None:
    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        listed = group.list_commands(ctx)
    assert "health" in listed
    assert listed == [name for name in GROUPS if name in listed]


def test_an_unknown_group_is_refused() -> None:
    assert invoke(["no-such-group"]).exit_code != 0


def _commands(group: click.Group, ctx: click.Context) -> Iterator[list[str]]:
    """Each command under ``group``, and each group, as it is typed."""
    for name in group.list_commands(ctx):
        found = group.get_command(ctx, name)
        assert found is not None, name
        yield [name]
        if isinstance(found, click.Group):
            with click.Context(found, parent=ctx) as inner:
                yield from ([name, *rest] for rest in _commands(found, inner))


def test_every_command_answers_help() -> None:
    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        commands = list(_commands(group, ctx))

    asked = {" ".join(c): invoke([*c, "--help"]) for c in commands}

    # One that does not import is left out of the listing, not refused.
    here = {name for name, (module, _) in GROUPS.items() if find_spec(module)}
    assert here <= asked.keys()
    assert [
        c for c, said in asked.items() if said.exit_code or "Usage" not in said.output
    ] == []


def test_every_group_command_has_translated_help() -> None:
    """Single-command groups registered via lazy_t('<name>.help') must resolve
    to real help copy, not fall back to the raw locale key (e.g. 'mcp.help')."""
    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        missing = [
            name
            for name in group.list_commands(ctx)
            if (cmd := group.get_command(ctx, name)) is not None
            and not isinstance(cmd, click.Group)
            and str(cmd.help) == f"{name}.help"
        ]
    assert missing == []
