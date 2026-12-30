"""A generated project's tests run in parallel, locally and in CI (#1647).

The template ran the whole suite in one process. Now pytest-xdist runs a
worker per CPU, and CI splits the suite into two jobs with ``--shard``
(tests/_shard.py in the project), behind one required ``test`` check.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from aegis.core.component_files import template_module
from tests.core._compose import generated_ci, pyproject, render


def test_a_worker_per_cpu_even_with_psutil_installed() -> None:
    """xdist's ``auto`` counts physical cores once psutil is importable,
    and the template ships psutil: half a GitHub runner."""
    data = pyproject()

    assert any(
        dep.startswith("pytest-xdist") for dep in data["dependency-groups"]["dev"]
    )
    assert "-n logical" in data["tool"]["pytest"]["ini_options"]["addopts"]


@pytest.mark.parametrize("database", [True, False])
def test_ci_runs_two_shards_behind_one_required_check(database: bool) -> None:
    jobs = generated_ci(include_database=database)["jobs"]

    assert jobs["test-shard"]["strategy"]["matrix"]["shard"] == [1, 2]
    run = jobs["test-shard"]["steps"][-1]["run"]
    assert "--shard ${{ matrix.shard }}/2" in run
    assert jobs["test"]["needs"] == ["test-shard"]
    assert jobs["test"]["if"] == "always()"


def test_the_baseline_rewrite_runs_under_xdist() -> None:
    """queryspy 0.7 workers hand their findings to the controller, which
    writes the baseline from the whole run, so the rewrite no longer needs
    ``-n 0`` (#1254)."""
    makefile = render("Makefile.jinja", include_database=True)
    tasks = render("pyproject.toml.jinja", include_database=True)
    for source in (makefile, tasks):
        line = next(
            ln for ln in source.splitlines() if "--queryspy-baseline-update" in ln
        )
        assert " -n 0 " not in line


def _item(nodeid: str, group: str | None = None) -> SimpleNamespace:
    marker = SimpleNamespace(args=(group,)) if group else None
    return SimpleNamespace(nodeid=nodeid, get_closest_marker=lambda name: marker)


def test_the_shards_split_every_test_once_and_evenly() -> None:
    """Every job collects the same tests and agrees on the split: each test
    runs in exactly one shard, a file or an ``xdist_group`` stays whole, and
    the shards come out even in size."""
    shard = template_module("generated_shard", "tests", "_shard.py")
    sizes = {"a": 40, "b": 25, "c": 20, "d": 10, "e": 5}
    tests = [
        _item(f"tests/test_{name}.py::t{i}")
        for name, count in sizes.items()
        for i in range(count)
    ]
    tests += [_item(f"tests/test_{f}.py::serial", group="db") for f in "xy"]
    ran: list[list[str]] = []
    for k in (1, 2):
        items = list(tests)
        dropped: list[Any] = []
        config = SimpleNamespace(
            getoption=lambda name, k=k: f"{k}/2",
            hook=SimpleNamespace(
                pytest_deselected=lambda items, dropped=dropped: dropped.extend(items)
            ),
        )
        shard.pytest_collection_modifyitems(config, items)
        assert len(items) + len(dropped) == len(tests)
        ran.append([item.nodeid for item in items])

    assert sorted(ran[0] + ran[1]) == sorted(t.nodeid for t in tests)
    files = [{nodeid.split("::")[0] for nodeid in run} for run in ran]
    assert not files[0] & files[1]
    serial = [{n for n in run if n.endswith("::serial")} for run in ran]
    assert sorted(map(len, serial)) == [0, 2]
    assert abs(len(ran[0]) - len(ran[1])) <= 2
