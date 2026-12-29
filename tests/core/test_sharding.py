"""``--shard K/N`` splits a run into N parallel CI jobs that add up to one.

Every test lands in exactly one shard, and what must share a process stays
together: a stack's generation tests (one ``aegis init`` per stack, reused),
and an ``xdist_group`` (pinned together on purpose).
"""

import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from tests.cli._stacks import STACK_COMBINATIONS
from tests.conftest import pytest_collection_modifyitems

REPO = Path(__file__).resolve().parents[2]
TARGETS = [
    "tests/cli/test_stack_generation.py",
    "tests/cli/test_stack_validation.py",
]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    # The repo's addopts carry -v, which turns -q's node ids into a tree.
    return subprocess.run(
        [sys.executable, "-m", "pytest", *TARGETS, "--collect-only", "-q"]
        + ["-o", "addopts=", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
    )


def _collect(*args: str) -> set[str]:
    result = _run(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return {line for line in result.stdout.splitlines() if "::" in line}


def test_the_shards_add_up_and_keep_each_stack_together() -> None:
    everything = _collect()
    # One test a stack in the generation file, one more in the validation's.
    assert len(everything) == 2 * len(STACK_COMBINATIONS)
    parts = [_collect("--shard", f"{k}/4") for k in range(1, 5)]

    assert set().union(*parts) == everything
    assert sum(len(part) for part in parts) == len(everything)
    # A stack's tests reuse its single generation, so they share a shard.
    shard_of: dict[str, set[int]] = {}
    for index, part in enumerate(parts):
        for node in part:
            stack = re.search(r"\[([^\]]+)\]$", node)
            if stack:
                shard_of.setdefault(stack.group(1), set()).add(index)
    assert len(shard_of) == len(STACK_COMBINATIONS)
    assert all(len(found) == 1 for found in shard_of.values())


def test_a_group_shares_a_shard_and_the_rest_go_by_file() -> None:
    """The group's tests are in files of their own: without it, those split."""
    files = [f"tests/test_{n}.py" for n in range(20)]
    grouped = {file for n, file in enumerate(files) if n % 2}

    def item(file: str, test: str) -> SimpleNamespace:
        marker = SimpleNamespace(args=("one",)) if file in grouped else None
        return SimpleNamespace(
            nodeid=f"{file}::{test}", get_closest_marker=lambda _name: marker
        )

    tests = [item(file, test) for file in files for test in ("a", "b")]
    kept = []
    for k in (1, 2):
        mine, dropped = [*tests], []
        hook = SimpleNamespace(
            pytest_deselected=lambda items, d=dropped: d.extend(items)
        )
        config = SimpleNamespace(getoption=lambda _name, k=k: f"{k}/2", hook=hook)
        pytest_collection_modifyitems(config, mine)
        assert len(mine) + len(dropped) == len(tests)
        kept.append({each.nodeid.split("::")[0] for each in mine})

    assert kept[0] | kept[1] == set(files)
    assert not kept[0] & kept[1]
    assert sorted(len(each & grouped) for each in kept) == [0, len(grouped)]


def test_a_malformed_shard_is_refused() -> None:
    result = _run("--shard", "3/2")

    assert result.returncode != 0
    assert "--shard" in result.stdout + result.stderr
