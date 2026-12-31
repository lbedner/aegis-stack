"""The CLI harness owns the one event loop an async command runs on, so it
is also where the process-shared cache is closed: after the command, inside
that loop. Closed any later, the Redis client's pool is torn down by the
garbage collector after the loop is gone ("RuntimeError: Event loop is
closed" at exit)."""

import ast
import asyncio
from pathlib import Path

import pytest

from app.cli import main as cli_main
from app.core.cache import get_cache


def _closing(monkeypatch: pytest.MonkeyPatch) -> list[asyncio.AbstractEventLoop]:
    closed_on: list[asyncio.AbstractEventLoop] = []

    async def aclose() -> None:
        closed_on.append(asyncio.get_running_loop())

    monkeypatch.setattr(get_cache(), "aclose", aclose)
    return closed_on


def test_the_cache_closes_on_the_commands_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    closed_on = _closing(monkeypatch)
    ran_on: list[asyncio.AbstractEventLoop] = []

    async def command() -> str:
        ran_on.append(asyncio.get_running_loop())
        return "synced"

    assert asyncio.run(cli_main.run_command(command())) == "synced"
    assert closed_on == ran_on


def test_a_failing_command_still_closes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    closed_on = _closing(monkeypatch)

    async def command() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(cli_main.run_command(command()))
    assert len(closed_on) == 1


def test_worker_pools_close_on_the_commands_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pools = pytest.importorskip("app.components.worker.pools")
    _closing(monkeypatch)
    closed_on: list[asyncio.AbstractEventLoop] = []
    ran_on: list[asyncio.AbstractEventLoop] = []

    async def shutdown_brokers() -> None:
        closed_on.append(asyncio.get_running_loop())

    monkeypatch.setattr(pools, "shutdown_brokers", shutdown_brokers)

    async def command() -> str:
        ran_on.append(asyncio.get_running_loop())
        return "queued"

    assert asyncio.run(cli_main.run_command(command())) == "queued"
    assert closed_on == ran_on


def test_unimported_worker_pools_are_not_imported_to_close(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    _closing(monkeypatch)
    monkeypatch.delitem(sys.modules, "app.components.worker.pools", raising=False)

    async def command() -> str:
        return "ok"

    assert asyncio.run(cli_main.run_command(command())) == "ok"
    assert "app.components.worker.pools" not in sys.modules


def test_logs_go_to_stderr_so_stdout_is_the_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unconfigured, structlog prints to stdout: a slow-query warning on
    the server landed among the keys ``storage check`` prints for ``aegis
    deploy-upload-storage`` to read (2026-10-16)."""
    import sys

    streams: list[object] = []
    monkeypatch.setattr(cli_main, "setup_logging", streams.append)
    monkeypatch.setattr(sys, "argv", ["app", "--help"])
    cli_main.main()
    assert streams == [sys.stderr]


def test_ctrl_c_in_an_async_command_exits_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sync command's Ctrl+C is Click's Abort. An async command runs on
    the loop ``main()`` owns, outside Click, so its interrupt reaches
    ``main()`` itself and has to end the same way."""
    _closing(monkeypatch)

    async def command() -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main, "setup_logging", lambda _stream: None)
    monkeypatch.setattr(cli_main, "app", lambda **_kwargs: command())
    with pytest.raises(SystemExit) as exited:
        cli_main.main()
    assert exited.value.code == 1


def test_a_plain_commands_exit_code_reaches_the_process() -> None:
    """Without standalone mode Click hands back a plain command's
    ``typer.Exit`` code instead of raising it; dropped, every failing
    plain command exited 0 to a script."""
    assert cli_main.exit_code_of(1) == 1
    assert cli_main.exit_code_of(None) == 0


def test_no_command_reports_its_own_exit_as_a_failure() -> None:
    """``typer.Exit`` is an ``Exception``: a handler that does not tell them
    apart adds a second error below the reason, and fails a command that was
    only told to stop. Raised in the ``try``, or by a function of the same
    file it calls."""
    trees = {
        path: ast.parse(path.read_text())
        for path in sorted(Path("app/cli").rglob("*.py"))
    }
    stops = {
        path: ["raise typer.Exit"]
        + [
            f" {node.name}("
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            and "raise typer.Exit" in ast.unparse(node)
        ]
        for path, tree in trees.items()
    }
    caught = [
        f"{path}:{node.lineno}"
        for path, tree in trees.items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Try)
        and any(stop in f" {ast.unparse(each)}" for each in node.body for stop in stops[path])
        and (takes := [ast.unparse(h.type) for h in node.handlers if h.type])
        and "Exception" in takes
        and "typer.Exit" not in takes
    ]
    assert caught == []
