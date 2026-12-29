"""The dev Tailwind watcher cannot stop rebuilding and stay stopped.

``tailwindcss --watch`` once logged a rebuild and then ignored every later
change while its container stayed Up, so new classes silently never reached
``app.css``. Docker does not restart an unhealthy container, so a
healthcheck alone would only have reported it. The watcher runs under
``tailwind_watch.sh``, which restarts it when it exits, or when a source
changed and no build followed by the next check. A build is the
``Done in <n>ms.`` line Tailwind prints, not ``app.css``'s mtime: Tailwind
skips writing an unchanged ``app.css``, so an edit that adds no class
leaves it older than the template on a perfectly healthy watcher.

These run the real script under ``sh`` with a stub ``tailwindcss``.
"""

import os
import shutil
import signal
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from tests._files import write_tree
from tests.core._compose import compose
from tests.core._templates import APP

WEB = "app/components/web_frontend"
SCRIPT = APP / "components/web_frontend/tailwind_watch.sh"
STUCK = "exec sleep 600"

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs sh")


class Watcher:
    """The script, over a ``tailwindcss`` that builds once and then does
    ``after``. ``said`` is its stderr, once it has ended."""

    said = ""

    def __init__(self, root: Path, after: str) -> None:
        self.root, self.page = root, root / f"{WEB}/templates/page.html"
        self.starts = 0
        files = {
            f"{WEB}/templates/page.html": "<p></p>\n",
            f"{WEB}/templates/old.html": '<p class="mt-8"></p>\n',
            f"{WEB}/static/input.css": "@tailwind base;\n",
            f"{WEB}/static/js/": "",
            "tailwind.config.js": "module.exports = {}\n",
            "tailwindcss": f'#!/bin/sh\necho start >> "{root}/starts"\n'
            f'echo "Done in 3ms."\n{after}\n',
        }
        write_tree(root, files)
        (root / "tailwindcss").chmod(0o755)

    def restarted(self, *, within: float = 10) -> bool:
        """Whether it starts once more in that time."""
        deadline, log = time.monotonic() + within, self.root / "starts"
        while time.monotonic() < deadline:
            starts = len(log.read_text().splitlines()) if log.exists() else 0
            if starts > self.starts:
                self.starts += 1
                return True
            time.sleep(0.05)
        return False


@contextmanager
def _watching(root: Path, after: str = STUCK, check: float = 0.3) -> Iterator[Watcher]:
    """Started, and its first build done. It is looked at each ``check``
    seconds, and restarted at the second look that finds it behind."""
    watcher = Watcher(root, after)
    env = {
        "TAILWIND_ROOT": str(root),
        "TAILWIND_BIN": str(root / "tailwindcss"),
        "TAILWIND_CHECK_SECONDS": str(check),
    }
    process = subprocess.Popen(
        ["sh", str(SCRIPT)],
        env={**os.environ, **env},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        assert watcher.restarted()
        time.sleep(0.5)  # the build it printed has been read
        yield watcher
    finally:
        process.send_signal(signal.SIGTERM)
        # Compose stops a container so. One that waits is killed.
        _, said = process.communicate(timeout=3)
        watcher.said = said.decode()
    assert process.returncode == 0


def test_one_that_stopped_rebuilding_is_restarted(tmp_path: Path) -> None:
    with _watching(tmp_path) as watcher:
        watcher.page.write_text('<p class="mt-4"></p>\n')
        assert watcher.restarted()
    assert "page.html changed and was not rebuilt" in watcher.said


def test_so_is_one_that_missed_a_deleted_file(tmp_path: Path) -> None:
    """That is never newer than the build, so the list is compared too."""
    with _watching(tmp_path) as watcher:
        watcher.page.with_name("old.html").unlink()
        assert watcher.restarted()


def test_and_one_that_exits(tmp_path: Path) -> None:
    with _watching(tmp_path, "exit 1") as watcher:
        assert watcher.restarted() and watcher.restarted()


def test_a_healthy_one_is_left_alone(tmp_path: Path) -> None:
    """It builds again and says so, but writes no ``app.css`` where the edit
    changed no class. And with nothing edited it says nothing."""
    page = f'"{tmp_path}/{WEB}/templates/page.html"'
    rebuilds = (
        f'touch "{tmp_path}/built"\nwhile sleep 0.1; do\n'
        f'  [ {page} -nt "{tmp_path}/built" ] || continue\n'
        f'  touch "{tmp_path}/built"; echo "Done in 2ms."\ndone'
    )
    # Time enough to build between two looks, on a busy machine too.
    with _watching(tmp_path, rebuilds, check=1) as watcher:
        assert not watcher.restarted(within=2.2)
        watcher.page.write_text("<p></p>\n<!-- no new class -->\n")
        assert not watcher.restarted(within=2.2)
    # Said before it waits to start again.
    assert "not rebuilt" not in watcher.said


def test_the_dev_stack_runs_it() -> None:
    stack = compose("dev", include_htmx=True)
    command = " ".join(stack["services"]["tailwind"]["command"])
    assert "tailwind_watch.sh" in command
    assert "npx tailwindcss" not in command
