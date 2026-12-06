#!/usr/bin/env python3
"""What each entrypoint costs to start, measured in a fresh subprocess.

``make footprint`` answers "what does this process cost to start" without
hand-rolling a script each time: one subprocess per target, so nothing
another entrypoint already imported is resident, and the numbers are the
import cost alone (the live containers carry runtime allocation on top).

The numbers are per-stack: a project with ``ai[rag]`` or voice looks
nothing like a base one, which is why this ships in the generated project
rather than only in the framework repo.

Usage::

    uv run python scripts/footprint.py                 # default targets
    uv run python scripts/footprint.py <module> ...    # specific targets

A default target whose module this project does not ship (no scheduler
selected, no worker) is skipped with a note, not an error.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any

# The entrypoints the stack actually ships, in process order. Existence is
# checked on disk, so a base stack (no scheduler) skips its rows quietly.
# The webserver row points at APP_TARGET's module rather than
# app.entrypoints.webserver: the entrypoint only supervises uvicorn/granian
# and loads the app lazily inside it (#2283).
DEFAULT_TARGETS = (
    "app.integrations.main",
    "app.entrypoints.scheduler",
    "app.components.worker.queues.system",
)

TOP_TENANTS = 5  # heaviest top-level packages shown per target
_MB = 1024 * 1024

# The child: a fresh interpreter, snapshot baseline RSS and loaded modules,
# import the target, and report the delta the import added. The result goes
# to a file, not stdout: an entrypoint may log to stdout on import (the
# scheduler does), and stdout is not a clean channel.
_PROBE = """
import importlib
import json
import sys
from collections import Counter

import psutil

process = psutil.Process()
before_rss = process.memory_info().rss
before_modules = set(sys.modules)

importlib.import_module(sys.argv[1])

added_modules = [name for name in sys.modules if name not in before_modules]
tenants = Counter(name.split(".")[0] for name in added_modules)
with open(sys.argv[2], "w") as result:
    json.dump({
        "rss": max(0, process.memory_info().rss - before_rss),
        "modules": len(added_modules),
        "tenants": tenants.most_common(5),
    }, result)
"""


class FootprintError(RuntimeError):
    """A target subprocess failed; the message is its own."""


@dataclass(frozen=True)
class Measurement:
    """What one target cost to import, as the report reads it."""

    target: str
    rss_mb: float
    modules: int
    tenants: tuple[tuple[str, int], ...]


def to_mb(rss_bytes: int) -> float:
    """Bytes as megabytes, rounded to 0.1 (the allocator is not bit-stable)."""
    return round(rss_bytes / _MB, 1)


def _module_file(target: str, root: Path) -> Path | None:
    """The file that would make ``target`` importable from ``root``, if any."""
    base = root.joinpath(*target.split("."))
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def present(target: str, root: Path) -> bool:
    """Whether this project ships ``target`` (checked on disk, never imported)."""
    return _module_file(target, root) is not None


def measure(target: str, root: Path) -> Measurement:
    """Import ``target`` in a fresh subprocess and read back its cost."""
    with tempfile.TemporaryDirectory() as workdir:
        result_path = Path(workdir) / "result.json"
        completed = subprocess.run(
            [sys.executable, "-c", _PROBE, target, str(result_path)],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if completed.returncode != 0 or not result_path.is_file():
            raise FootprintError(
                f"{target} failed to import:\n{completed.stderr.strip()}"
            ) from None
        data: dict[str, Any] = json.loads(result_path.read_text())
    return Measurement(
        target=target,
        rss_mb=to_mb(int(data["rss"])),
        modules=int(data["modules"]),
        tenants=tuple((name, count) for name, count in data["tenants"]),
    )


def render(rows: list[Measurement]) -> str:
    """The report as text: one row per target, like the ticket's tables."""
    header = ("entrypoint", "RSS on import", "modules", "heaviest tenants")
    body = [
        (
            row.target,
            f"{row.rss_mb:.1f} MB",
            str(row.modules),
            ", ".join(f"{name}:{count}" for name, count in row.tenants),
        )
        for row in rows
    ]
    widths = [
        max(len(header[column]), *(len(row[column]) for row in body))
        for column in range(len(header))
    ]
    lines = ["  ".join(name.ljust(widths[index]) for index, name in enumerate(header))]
    lines += [
        "  ".join(cell.ljust(widths[index]) for index, cell in enumerate(row))
        for row in body
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Measure each target and print the report; exits non-zero on failure."""
    args = list(argv) if argv is not None else sys.argv[1:]
    root = Path(__file__).resolve().parent.parent
    targets = args or list(DEFAULT_TARGETS)

    rows: list[Measurement] = []
    for target in targets:
        if not args and not present(target, root):
            print(f"skipped {target} (not shipped by this stack)")
            continue
        rows.append(measure(target, root))

    print(render(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
