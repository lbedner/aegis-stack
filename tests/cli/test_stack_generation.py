"""Every stack of the matrix (``_stacks.py``) generates, and holds what it
should. Whether it also works is test_stack_validation.py's."""

from collections.abc import Callable
from pathlib import Path

import pytest

from ._project import dependencies_of, services_of
from ._stacks import STACK_COMBINATIONS, StackCombination

# Slow: this file runs in CI's own ``generation`` jobs (sharded, in parallel
# with ``test``) and locally as ``make test-stacks``. In the fast lane too it
# ran twice per PR and, pinned to one xdist worker, set the length of
# ``test`` (#1355).
pytestmark = [pytest.mark.slow, pytest.mark.xdist_group("generated_stacks")]

# Every stack has both, the Flet dashboard beside the htmx one included.
FILES = [
    "app/components/backend/",
    "app/components/frontend/main.py",
    "app/entrypoints/webserver.py",
    "Makefile",
]
CONTAINERS = {"webserver", "test_runner"}
DEPENDENCIES = {"fastapi", "flet", "uvicorn"}


@pytest.mark.parametrize("combination", STACK_COMBINATIONS, ids=lambda x: x.name)
def test_a_stack_holds_what_it_was_asked_for(
    combination: StackCombination, generated_stack: Callable[[StackCombination], Path]
) -> None:
    project = generated_stack(combination)

    assert set(services_of(project)) == CONTAINERS | combination.containers
    wanted = [*FILES, *combination.files]
    assert [path for path in wanted if not (project / path).exists()] == []
    assert DEPENDENCIES | set(combination.dependencies) <= dependencies_of(project)
