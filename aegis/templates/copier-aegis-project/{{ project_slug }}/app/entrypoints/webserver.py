#!/usr/bin/env python3
"""
Web server entry point for Aegis Stack.
Runs FastAPI + Flet only (clean separation of concerns).

The ASGI server is chosen at run time by ``WEBSERVER_ENGINE``, which
``make serve ENGINE=granian`` sets for one run, and Overseer > Settings
saves for the next start (with ``WEBSERVER_LOOP``). Both engines serve the
same app object; nothing about the application changes with the choice.
"""

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import uvicorn
from uvicorn.supervisors import ChangeReload

from app.core.config import settings
from app.core.log import apply_log_level, logger, setup_logging
from app.core.loops import check_engine_loop, resolve_loop
from app.entrypoints.reloading import killed

# Import string rather than the app object: both engines need one to
# respawn reload workers in a fresh process.
APP_TARGET = "app.integrations.main:create_integrated_app"


def create_integrated_app() -> Any:
    """The app, for a path that serves it in this process.

    Imported here, not at module scope. With reload on, this process is
    only the supervisor - it watches files and respawns a worker that
    imports the app from ``APP_TARGET`` itself - and a module-level import
    held every service, router and SDK in it for nothing: 201 MB against
    the 46 MB it needs (#1444). An OOM then killed the worker, the
    supervisor lived on holding the port, and every request hung.
    """
    from app.integrations.main import create_integrated_app as create

    return create()


# Every interface: the container publishes the port, nothing else reaches it.
HOST = "0.0.0.0"
# Seconds a reload waits for the old worker before killing it. A clean
# stop takes milliseconds; this only ever cuts off one that is stuck.
RELOAD_KILL_TIMEOUT = 5


def app_package_dir() -> Path:
    """The directory reload watchers are scoped to.

    Unscoped, a watcher covers the whole working directory, which in the
    dev container is the bind mount with the host's ``.venv`` in it; a
    ``uv sync`` on the host then restarts the server in a storm. Matches
    the scheduler's and worker's watchers in ``scripts/entrypoint.sh``.
    """
    return Path(__file__).resolve().parents[1]


# Run in a Python of its own: the saved settings applied, then each one
# applied as JSON, alone on stdout (its log goes to stderr).
_READ = """
import asyncio, json, sys
from app.core.boot import release
from app.core.config import settings
from app.core.log import logger, setup_logging
from app.core.saved_settings import apply_saved
setup_logging(sys.stderr)
async def read():
    try:
        return await apply_saved()
    except Exception:
        logger.exception("Could not apply saved settings")
        return []
    finally:
        await release()
print(json.dumps({name: getattr(settings, name) for name in asyncio.run(read())}))
"""


def apply_saved() -> None:
    """What the Overseer saved, the engine and loop among it, applied before
    either is read, as every process applies it before its own work; only
    what this environment can start applies (their ``choices``).

    Read in a Python of its own, which exits: reading them imports the store
    behind them, about 100 MB, and this process only supervises (granian's
    main process, in production too) and would keep it for its life (#2159).
    Where it serves too (uvicorn without reload), that costs a second at
    boot: which engine runs is itself saved, so it is not known before.
    """
    setup_logging()
    read = subprocess.run(
        [sys.executable, "-c", _READ],
        cwd=app_package_dir().parent,
        stdout=subprocess.PIPE,  # its log and errors go where this process's do
        text=True,
    )
    if read.returncode != 0:
        # Never stops the start: on ``.env``, as ``app.core.boot`` boots.
        logger.error("Could not read the saved settings (its error is above)")
        return
    for name, value in json.loads(read.stdout).items():
        setattr(settings, name, value)
    apply_log_level()


def uvicorn_settings(loop: str) -> dict[str, Any]:
    """What both uvicorn call sites share.

    One place on purpose: a server-level setting has to land on the reload
    path AND the production path, and a setting added to only one of them
    means dev and prod quietly serve differently.
    """
    check_engine_loop("uvicorn", loop)
    return {
        "host": HOST,
        "port": settings.PORT,
        "loop": loop,
        # Uvicorn's websockets layer pings every 20s and drops the socket
        # when a proxy delays the pong, which killed Flet's connection
        # behind Traefik. Granian needs no equivalent; it sends no ping.
        "ws_ping_interval": None,
        "ws_ping_timeout": None,
        # Uvicorn would believe X-Forwarded-For from loopback on its own, and
        # granian never does: TrustedProxyMiddleware decides for both.
        "proxy_headers": False,
    }


def _zuvloop_run(coro: Any) -> None:
    """Run a coroutine on zuvloop's loop.

    Indirected so tests can stand in for it without importing a Zig
    extension, and imported lazily so 3.13 never reaches for it.
    """
    import zuvloop

    zuvloop.run(coro)


def serve_zuvloop(loop: str) -> None:
    """uvicorn on zuvloop.

    ``uvicorn.run()`` owns the event loop, so a loop uvicorn does not know
    by name is unreachable through it. ``loop="none"`` is uvicorn's hook
    for that: it sets up nothing, and whoever calls ``Server.serve()``
    supplies the loop.
    """
    config = uvicorn.Config(
        create_integrated_app(), **{**uvicorn_settings(loop), "loop": "none"}
    )
    _zuvloop_run(uvicorn.Server(config).serve())


# uvicorn's reloader for what is installed (watchfiles', else polling).
class Respawning(ChangeReload):  # ty: ignore[unsupported-base]
    """uvicorn's reload supervisor, which also starts a new webserver
    process when the one it ran was killed. Uvicorn's restarts it only on
    a change: one killed (out of memory) left the supervisor holding the
    port with nothing serving it, every request hanging, and the
    container, its main process alive, never restarted. One that exited
    itself (code that fails to import) waits for the change that fixes
    it, as before: a new one would only fail again, in a loop."""

    def should_restart(self) -> list[Path] | None:
        if (cause := killed(self.process.exitcode)) is not None:
            logger.error(f"The webserver process was killed ({cause}); starting anew.")
            self.restart()
            return None  # started anew: a change waiting is in it already
        return super().should_restart()


def serve_reloading(loop: str) -> None:
    """uvicorn with reload, as ``uvicorn.run`` serves it but supervised by
    ``Respawning``: the app as an import string, which each new process
    imports itself."""
    config = uvicorn.Config(
        APP_TARGET,
        factory=True,
        reload=True,
        reload_dirs=[str(app_package_dir())],
        timeout_graceful_shutdown=5,
        **uvicorn_settings(loop),
    )
    server = uvicorn.Server(config)
    Respawning(config, target=server.run, sockets=[config.bind_socket()]).run()


def serve_uvicorn(loop: str) -> None:
    if loop == "zuvloop":
        if settings.AUTO_RELOAD:
            # uvicorn's reloader is a supervisor that spawns child
            # processes; there is no coroutine to hand zuvloop.
            raise ValueError(
                "zuvloop cannot be used with reload. Run with AUTO_RELOAD "
                "off, or develop on uvloop and deploy on zuvloop."
            )
        serve_zuvloop(loop)
        return

    if settings.AUTO_RELOAD:
        serve_reloading(loop)
        return

    # Use the integration layer (handles webserver hooks, service discovery, etc.)
    uvicorn.run(create_integrated_app(), **uvicorn_settings(loop))


def serve_granian(loop: str) -> None:
    # Imported here, not at module scope: the default engine must not need
    # the alternate one installed. A stale image that predates the granian
    # dependency keeps serving on uvicorn instead of failing to import.
    check_engine_loop("granian", loop)

    from granian import Granian
    from granian.constants import Interfaces, Loops

    # No websocket ping settings to mirror from the uvicorn path: granian
    # sends no server-initiated keepalive ping, so the timeout that closed
    # Flet's socket behind a proxy has no equivalent here.
    Granian(
        target=APP_TARGET,
        factory=True,
        address=HOST,
        port=settings.PORT,
        interface=Interfaces.ASGI,
        loop=Loops(loop),
        websockets=True,
        reload=settings.AUTO_RELOAD,
        reload_paths=[app_package_dir()],
        # Granian defaults this off, so a worker that exits is never
        # replaced. On in dev, off in production, where granian then
        # exits, the container with it, and its restart policy starts a
        # new one; respawning would hide a crashloop.
        #
        # Measured caveat: this does NOT rescue a reload into code that
        # fails to import. Granian still tears the server down, and the
        # repaired file does not bring it back. The flag covers a worker
        # that dies while running, not one that dies on the way up.
        respawn_failed_workers=settings.AUTO_RELOAD,
        # Granian waits on a stopping worker forever by default, and a
        # worker holding an open dashboard websocket never finishes
        # stopping: a reload then leaves nothing on the port. Bounded in
        # dev only; in production a stop is a deploy, which the container
        # runtime already bounds.
        workers_kill_timeout=RELOAD_KILL_TIMEOUT if settings.AUTO_RELOAD else None,
    ).serve()


def main() -> None:
    """Main webserver entry point"""
    apply_saved()  # logging set up first, as every process's boot does
    engine = settings.WEBSERVER_ENGINE
    # Resolved once, here, and carried. Four separate calls agreed only
    # because the function is deterministic; the log line in particular
    # must name the loop that actually runs, not one computed again.
    loop = resolve_loop()
    # Named in the log because it is otherwise invisible: nothing
    # downstream reports which one a process ended up on.
    logger.info(f"Starting Aegis Stack Web Server ({engine} on {loop})...")

    if engine == "uvicorn":
        serve_uvicorn(loop)
        return
    if engine == "granian":
        serve_granian(loop)
        return
    raise ValueError(
        f"Unknown WEBSERVER_ENGINE {engine!r}. Valid engines: uvicorn, granian."
    )


if __name__ == "__main__":
    # Granian spawns its workers rather than forking, so they re-import
    # this module. Serving from anywhere but behind this guard makes the
    # child re-enter main() and die in multiprocessing's bootstrap check.
    main()
