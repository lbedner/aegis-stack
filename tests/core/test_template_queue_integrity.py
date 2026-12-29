"""Every queue module the template ships is a queue something serves.

The template once shipped ``app/components/worker/queues/media.py``: a full
arq ``WorkerSettings`` with an empty ``functions`` list, its real tasks
commented out, and no ``worker-media`` service in the compose file. It read
as a shipped feature, appeared in ``aegis init``'s queue listing, and
collided with the media plugin's own ``media`` queue.

A queue module is only real when it declares tasks *and* a container runs
it. This test guards both halves, so the stub cannot come back as either
half alone.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from aegis.constants import WorkerBackends
from tests.core._compose import compose
from tests.core._templates import APP

# Only arq queue modules are named ``<queue>.py``; the other engines append
# their own suffix (``system_taskiq.py``), so they are the same queue.
OTHER_ENGINES = ("_dramatiq.py", "_taskiq.py")


def template_queue_modules() -> list[Path]:
    """The template's arq queue modules, one per queue name."""
    return sorted(
        path
        for path in (APP / "components/worker/queues").glob("*.py")
        if path.name != "__init__.py" and not path.name.endswith(OTHER_ENGINES)
    )


def worker_functions(module: Path) -> list[ast.expr] | None:
    """The ``functions`` list assigned in ``WorkerSettings``, if any."""
    tree = ast.parse(module.read_text())
    for node in tree.body:
        if not isinstance(node, ast.ClassDef) or node.name != "WorkerSettings":
            continue
        for stmt in node.body:
            if not isinstance(stmt, ast.Assign):
                continue
            targets = [t.id for t in stmt.targets if isinstance(t, ast.Name)]
            if "functions" in targets and isinstance(stmt.value, ast.List):
                return stmt.value.elts
    return None


MODULES = template_queue_modules()


def test_template_ships_the_queues_it_claims() -> None:
    """The stack's own queues are discovered by globbing this directory."""
    assert {module.stem for module in MODULES} >= {"system", "load_test"}


@pytest.mark.parametrize("module", MODULES, ids=lambda path: path.stem)
def test_a_queue_has_tasks_and_a_module_for_each_engine(module: Path) -> None:
    assert worker_functions(module), "a queue with no tasks: no worker serves it"
    for engine in OTHER_ENGINES:
        assert module.with_name(module.stem + engine).is_file()


@pytest.mark.parametrize("backend", WorkerBackends.ALL)
def test_every_template_queue_has_a_worker_container(backend: str) -> None:
    """The meetings service ships its own queue and its own worker, so the
    stack with both is the one that has every queue module."""
    stack = compose(include_worker=True, include_meetings=True, worker_backend=backend)
    workers = {f"worker-{module.stem.replace('_', '-')}" for module in MODULES}
    assert workers <= stack["services"].keys()
