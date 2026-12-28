"""Where the scheduler asked for keeps its jobs, and the database that brings."""

import pytest

from aegis.cli.utils import detect_scheduler_backend
from aegis.core.selection import SelectionError, check_components


@pytest.mark.parametrize(
    ("components", "backend"),
    [
        (["redis", "worker"], "memory"),
        (["scheduler", "redis"], "memory"),
        (["scheduler[sqlite]", "redis"], "sqlite"),
        (["worker", "scheduler[postgres]"], "postgres"),
        # A plain scheduler keeps them in the database that is there.
        (["scheduler", "database", "redis"], "sqlite"),
        (["scheduler", "database[postgres]"], "postgres"),
        (["scheduler[postgres]", "database", "redis"], "postgres"),
    ],
)
def test_where_the_jobs_are_kept(components: list[str], backend: str) -> None:
    assert detect_scheduler_backend(components) == backend


@pytest.mark.parametrize(
    ("components", "selected"),
    [
        (
            "scheduler[sqlite],redis",
            ["database[sqlite]", "redis", "scheduler[sqlite]"],
        ),
        ("scheduler[postgres]", ["database[postgres]", "scheduler[postgres]"]),
        ("scheduler,redis", ["redis", "scheduler"]),
        # An existing database of the same engine is kept, not doubled.
        ("scheduler[sqlite],database", ["database", "scheduler[sqlite]"]),
        (
            "scheduler[postgres],database[neon]",
            ["database[neon]", "scheduler[postgres]"],
        ),
    ],
)
def test_a_scheduler_brings_its_database(components: str, selected: list[str]) -> None:
    assert sorted(check_components(components)) == selected


@pytest.mark.parametrize(
    ("components", "backend", "engine"),
    [
        ("scheduler[sqlite],database[postgres]", "sqlite", "postgres"),
        ("scheduler[postgres],database", "postgres", "sqlite"),
    ],
)
def test_a_database_of_another_engine_is_refused(
    components: str, backend: str, engine: str
) -> None:
    why = f"scheduler backend '{backend}': .* engine is '{engine}'"
    with pytest.raises(SelectionError, match=why):
        check_components(components)
