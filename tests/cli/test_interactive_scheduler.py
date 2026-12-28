"""What the quick prompts of ``aegis init`` make of a scheduler: whether its
jobs are kept, and the database that keeps them."""

from unittest.mock import patch

import pytest

from aegis.cli.interactive import (
    interactive_project_selection,
    set_database_engine_selection,
    set_postgres_provider_selection,
)
from aegis.constants import ComponentNames, WorkerBackends
from tests.cli.test_utils import asked_services

SCREENS = len(ComponentNames.INFRASTRUCTURE_ORDER) + len(asked_services())
SCHEDULER, KEPT = "Add Scheduler?", "persist scheduled jobs?"
DATABASE = "Add Database?"


@pytest.mark.parametrize(
    ("engine", "yes", "asked", "components", "backend"),
    [
        # Keeping the jobs is one more question, the database one fewer.
        (
            "sqlite",
            [SCHEDULER, KEPT],
            SCREENS,
            ["scheduler[sqlite]", "database[sqlite]"],
            "sqlite",
        ),
        (
            "postgres",
            [SCHEDULER, KEPT],
            SCREENS,
            ["scheduler[postgres]", "database[postgres]"],
            "postgres",
        ),
        (None, [SCHEDULER], SCREENS + 1, ["scheduler"], "memory"),
        # The worker brings redis, which is then not asked about.
        (
            "sqlite",
            ["Add Worker?", SCHEDULER, KEPT],
            SCREENS - 1,
            ["redis", "worker", "scheduler[sqlite]", "database[sqlite]"],
            "sqlite",
        ),
        ("sqlite", [DATABASE], SCREENS, ["database"], "memory"),
        # Chosen for something else, it keeps no jobs.
        (
            "sqlite",
            [SCHEDULER, DATABASE],
            SCREENS + 1,
            ["scheduler", "database"],
            "memory",
        ),
        (None, [], SCREENS, [], "memory"),
    ],
)
def test_what_the_answers_select(
    engine: str | None,
    yes: list[str],
    asked: int,
    components: list[str],
    backend: str,
) -> None:
    # Chosen beforehand: the pickers of an engine and its host ask nothing.
    set_database_engine_selection(engine)
    set_postgres_provider_selection("container")
    with (
        patch(
            "aegis.cli.interactive.select_worker_backend",
            return_value=WorkerBackends.ARQ,
        ),
        patch(
            "typer.confirm",
            side_effect=lambda prompt, **_: any(said in prompt for said in yes),
        ) as confirm,
    ):
        selected, scheduler, services, _ = interactive_project_selection()
    assert (selected, scheduler, services) == (components, backend, [])
    assert confirm.call_count == asked
