import hashlib
import os
import re
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

# Pin SQLAlchemy's sqlite dialect into ``sys.modules`` at worker startup.
# ``create_engine("sqlite://...")`` lazily ``__import__``s the dialect on first
# use; under heavy parallel load (xdist workers + many subprocess-spawning
# tests) that import can transiently fail on resource pressure, which
# SQLAlchemy reports as the misleading
# ``NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:sqlite``.
# Importing it now means the lazy import always resolves from cache (no
# filesystem I/O), so it can never fail mid-run.
import sqlalchemy.dialects.sqlite  # noqa: E402, F401

from aegis.cli.interactive import clear_all_selections


@pytest.fixture(autouse=True, scope="session")
def copier_cache() -> Iterator[None]:
    """Copier keeps one clone of a template per machine, and two processes
    writing to it at once fail on git's lock. Each worker keeps its own, and
    none is left in the developer's."""
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as cache,
        pytest.MonkeyPatch.context() as patch,
    ):
        patch.setenv("COPIER_CACHE_DIR", cache)
        yield


@pytest.fixture(autouse=True)
def nothing_chosen() -> Iterator[None]:
    """What one test chose in the CLI's prompts does not reach the next."""
    clear_all_selections()
    yield
    clear_all_selections()


def pytest_configure(config: Any) -> None:
    """Give git an identity for this run without touching the machine's.

    Project generation and several update tests run ``git commit``, which
    needs a name and an email. This used to write them to ``--global``
    config on every invocation, so anyone running ``make test`` had
    ``~/.gitconfig`` rewritten to "Aegis Test" and started authoring their
    own commits under it (#1065).

    The environment carries the same information to every subprocess and
    is gone when the run ends. ``GIT_CONFIG_GLOBAL`` pointing at a file
    that does not exist also means the developer's real global config
    cannot influence a test, which is the other half of the isolation.
    """
    os.environ.setdefault("GIT_AUTHOR_NAME", "Aegis Test")
    os.environ.setdefault("GIT_AUTHOR_EMAIL", "test@aegis-stack.dev")
    os.environ.setdefault("GIT_COMMITTER_NAME", "Aegis Test")
    os.environ.setdefault("GIT_COMMITTER_EMAIL", "test@aegis-stack.dev")
    os.environ.setdefault(
        "GIT_CONFIG_GLOBAL", str(Path(tempfile.gettempdir()) / "aegis-tests-gitconfig")
    )


def pytest_addoption(parser: Any) -> None:
    """Add custom pytest options."""
    parser.addoption(
        "--shard",
        default=None,
        metavar="K/N",
        help="run only the K-th of N parallel slices of the selected tests (CI)",
    )


def _parse_shard(spec: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)/(\d+)", spec)
    if not match or not 1 <= int(match[1]) <= int(match[2]):
        raise pytest.UsageError(f"--shard expects K/N with 1 <= K <= N, got {spec!r}")
    return int(match[1]), int(match[2])


def _shard_key(item: Any) -> str:
    """What has to run in one process: a stack's tests reuse its single
    generation, and an ``xdist_group`` is pinned together on purpose.
    Anything else splits by file."""
    callspec = getattr(item, "callspec", None)
    if callspec is not None and "combination" in callspec.params:
        return f"stack:{callspec.params['combination'].name}"
    group = item.get_closest_marker("xdist_group")
    if group is not None:
        return f"group:{group.args[0]}"
    return item.nodeid.split("::")[0]


def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    """``--shard K/N``: keep the K-th of N slices, split by a stable hash."""
    spec = config.getoption("--shard")
    if not spec:
        return
    k, n = _parse_shard(spec)
    keep, drop = [], []
    for item in items:
        digest = hashlib.sha1(_shard_key(item).encode()).hexdigest()
        (keep if int(digest, 16) % n == k - 1 else drop).append(item)
    items[:] = keep
    config.hook.pytest_deselected(items=drop)
