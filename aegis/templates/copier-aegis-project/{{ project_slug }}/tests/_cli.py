"""Run a project CLI command the way ``main()`` does, output captured."""

import sys
from types import SimpleNamespace

import click
from typer.testing import CliRunner

from app.cli.main import app, exit_code_of

runner = CliRunner()


def invoke(args: list[str], input: str | None = None) -> SimpleNamespace:
    """The runner's own ``invoke`` never awaits an async command, and
    awaiting it after the runner returns would print past the capture; so
    the command is parsed and its coroutine run by the harness, all inside
    one isolation. ``input`` is what the command reads from stdin."""
    code = 0
    with runner.isolation(input=input) as (stdout, _stderr, _output):
        try:
            code = exit_code_of(app(args, standalone_mode=False))
        except click.exceptions.Exit as exc:
            code = exc.exit_code
        except click.exceptions.ClickException as exc:
            exc.show()
            code = exc.exit_code
        except SystemExit as exc:
            # main() lets a command's sys.exit end the process with its code.
            code = exc.code if isinstance(exc.code, int) else int(exc.code is not None)
        # print() is buffered in the runner's wrapper; the runner's own
        # invoke flushes it before reading, so this does too.
        sys.stdout.flush()
        output = stdout.getvalue().decode()
    return SimpleNamespace(exit_code=code, output=output)


def printed(*args: str) -> str:
    """What the command printed, having succeeded."""
    result = invoke(list(args))
    assert result.exit_code == 0, result.output
    return result.output
