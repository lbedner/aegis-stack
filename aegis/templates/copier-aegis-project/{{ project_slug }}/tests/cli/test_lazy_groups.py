"""The CLI's command groups load when run (``app.cli.main.LazyGroups``):
a command imports its own group, not every group's; a listing shows them
all, in the table's order."""

from collections.abc import Iterator
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys

import click
import pytest
import typer

from app.cli import main as cli_main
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
    built_in = [name for name in GROUPS if name in listed]
    assert listed[: len(built_in)] == built_in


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


def _write_cli_module(
    request: pytest.FixtureRequest, filename: str, source: str
) -> Path:
    """Write a temporary module under ``app/cli/`` and clean it up after."""
    cli_dir = Path(cli_main.__file__).resolve().parent
    path = cli_dir / filename
    mod_name = f"app.cli.{path.stem}"
    cmd_name = path.stem.replace("_", "-")
    path.write_text(source, encoding="utf-8")

    def _cleanup() -> None:
        path.unlink(missing_ok=True)
        sys.modules.pop(mod_name, None)
        cli_main.LazyGroups.loaded.pop(cmd_name, None)

    request.addfinalizer(_cleanup)
    return path


def test_a_project_command_file_is_found_with_docstring_help(
    request: pytest.FixtureRequest,
) -> None:
    """A module directly in ``app/cli/`` with top-level ``app = typer.Typer(...)``
    becomes a command group named with dashes and takes its help text from the
    first line of the module's docstring, without being imported by other groups."""
    _write_cli_module(
        request,
        "my_reports.py",
        '''"""Weekly project reports.

More detail that should not appear on the first line.
"""

import typer

app = typer.Typer()


@app.command()
def show() -> None:
    """Show the latest report."""
    typer.echo("report-ok")
''',
    )

    # Another group's command never imports the discovered module.
    health_probe = (
        "import sys\n"
        "from app.cli.main import app\n"
        "try:\n"
        "    app(['health', '--help'], standalone_mode=False)\n"
        "except SystemExit:\n"
        "    pass\n"
        "print('app.cli.my_reports' in sys.modules)\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", health_probe],
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip().splitlines()[-1] == "False"

    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        listed = group.list_commands(ctx)
        found = group.get_command(ctx, "my-reports")

    assert "my-reports" in listed
    assert found is not None
    assert found.help == "Weekly project reports."

    ran = invoke(["my-reports", "show"])
    assert ran.exit_code == 0
    assert "report-ok" in ran.output


def test_a_helper_module_without_app_is_ignored_without_importing(
    request: pytest.FixtureRequest,
) -> None:
    """A helper in ``app/cli/`` with no top-level ``app`` is skipped by AST
    inspection and is never imported even when listing commands."""
    _write_cli_module(
        request,
        "cli_scratch_helper.py",
        '''"""Helper module that must not be imported."""

raise RuntimeError("helper module was imported during CLI discovery")
''',
    )

    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        listed = group.list_commands(ctx)

    assert "cli-scratch-helper" not in listed
    assert "app.cli.cli_scratch_helper" not in sys.modules


def test_a_name_already_in_groups_keeps_its_entry(
    request: pytest.FixtureRequest,
) -> None:
    """A file whose derived command name clashes with ``GROUPS`` does not
    shadow or duplicate the built-in entry."""
    _write_cli_module(
        request,
        "settings.py",
        '''"""Shadow settings module."""

import typer

app = typer.Typer()


@app.command()
def shadow_only() -> None:
    """Should never replace built-in settings."""
''',
    )

    group = typer.main.get_command(app)
    assert isinstance(group, click.Group)
    with click.Context(group) as ctx:
        listed = group.list_commands(ctx)
        resolved = group.get_command(ctx, "settings")

    assert listed.count("settings") == 1
    assert isinstance(resolved, click.Group)
    with click.Context(resolved) as inner:
        assert "shadow-only" not in resolved.list_commands(inner)
    assert "app.cli.settings" not in sys.modules
