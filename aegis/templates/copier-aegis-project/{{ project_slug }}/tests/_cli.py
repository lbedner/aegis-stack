"""Run a project CLI command the way ``main()`` does, output captured."""

from collections.abc import Iterator
from contextlib import contextmanager
import inspect
import json
import subprocess
import sys
from types import SimpleNamespace
from typing import Any

import click
import structlog
from typer.testing import CliRunner

from app.cli.main import app, exit_code_of
from app.core import log

runner = CliRunner()


@contextmanager
def _isolated(input: str | None) -> Iterator[SimpleNamespace]:
    """What the command run inside prints (``output``, and ``stderr``) and
    the ``exit_code`` it set, or left with."""
    said = SimpleNamespace(exit_code=0, output="", stderr="")
    with runner.isolation(input=input) as (stdout, stderr, _output):
        # main() calls setup_logging(sys.stderr); match it while structlog is unconfigured.
        restore_structlog = not log._logging_configured
        if restore_structlog:
            was_configured = structlog.is_configured()
            previous_config = structlog.get_config()
            structlog.configure(
                logger_factory=structlog.PrintLoggerFactory(file=sys.stderr)
            )
        try:
            yield said
        except click.exceptions.Exit as exc:
            said.exit_code = exc.exit_code
        except click.exceptions.ClickException as exc:
            exc.show()
            said.exit_code = exc.exit_code
        except SystemExit as exc:
            # main() lets a command's sys.exit end the process with its code.
            said.exit_code = (
                exc.code if isinstance(exc.code, int) else int(exc.code is not None)
            )
        finally:
            if restore_structlog and not log._logging_configured:
                if was_configured:
                    structlog.configure(**previous_config)
                else:
                    structlog.reset_defaults()
        # print() is buffered in the runner's wrapper; the runner's own
        # invoke flushes it before reading, so this does too.
        sys.stdout.flush()
        said.output = stdout.getvalue().decode()
        said.stderr = stderr.getvalue().decode() if stderr else ""


def invoke(args: list[str], input: str | None = None) -> SimpleNamespace:
    """The runner's own ``invoke`` never awaits an async command, and
    awaiting it after the runner returns would print past the capture; so
    the command is parsed and its coroutine run by the harness, all inside
    one isolation. ``input`` is what the command reads from stdin."""
    with _isolated(input) as said:
        said.exit_code = exit_code_of(app(args, standalone_mode=False))
    return said


async def invoked(*args: str, input: str | None = None) -> SimpleNamespace:
    """``invoke`` in the test's own loop, for a command that reads and writes
    the test's session (``tests._session.opens``)."""
    with _isolated(input) as said:
        result = app(list(args), standalone_mode=False)
        if inspect.iscoroutine(result):
            await result
        else:
            said.exit_code = exit_code_of(result)
    return said


def _told(ran: SimpleNamespace, code: int) -> str:
    assert ran.exit_code == code, ran.output
    return ran.output


def printed(*args: str, code: int = 0) -> str:
    """What the command printed, having left with ``code``."""
    return _told(invoke(list(args)), code)


async def said(*args: str, code: int = 0, input: str | None = None) -> str:
    """``printed`` in the test's own loop (``invoked``)."""
    return _told(await invoked(*args, input=input), code)


def last_json(output: str) -> Any:
    """What a command printed for a program to read: its last line. A log
    line after it is this process's alone; ``main()`` logs to stderr."""
    lines = [line for line in output.splitlines() if line.startswith(("{", "["))]
    return json.loads(lines[-1])


def alone(*args: str) -> str:
    """What the command prints on stdout in a fresh process, as a program
    reads it: what the app logs as it is built goes to stderr."""
    command = [sys.executable, "-m", "app.cli.main", *args]
    run = subprocess.run(command, capture_output=True, text=True)
    # What the command said on stderr, in the failure: CI keeps nothing else.
    assert run.returncode == 0, run.stderr[-4000:]
    return run.stdout
