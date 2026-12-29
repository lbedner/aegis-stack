"""The API models a project gets follow its worker and scheduler, nothing else.

``app/components/backend/api/models.py`` is one template with two gates:
the worker's task models (``include_worker``) and the scheduler's (any
backend but ``memory``). Worker models once sat under the scheduler's gate,
so a worker-only project had none. This renders the template for every
combination and reads the classes back; it used to run a full ``aegis
init`` per matrix stack to read the same file.
"""

import ast

import pytest

from tests.core._compose import render

WORKER = {
    "TaskRequest",
    "TaskResponse",
    "TaskListResponse",
    "TaskStatusResponse",
    "TaskResultResponse",
    "LoadTestRequest",
    "LoadTestStatus",
    "LoadTestResults",
}
SCHEDULER = {
    "ScheduledTaskListResponse",
    "ScheduledTaskDetailResponse",
    "JobExecutionRead",
    "TriggerJobResponse",
}


def _classes(**answers: object) -> set[str]:
    text = render("app/components/backend/api/models.py.jinja", **answers)
    tree = ast.parse(text)  # every combination is valid Python
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)}


@pytest.mark.parametrize("include_worker", [True, False])
@pytest.mark.parametrize("scheduler_backend", ["memory", "sqlite", "postgres"])
def test_each_gate_brings_exactly_its_models(
    include_worker: bool, scheduler_backend: str
) -> None:
    classes = _classes(
        include_worker=include_worker, scheduler_backend=scheduler_backend
    )

    assert classes & WORKER == (WORKER if include_worker else set())
    scheduled = scheduler_backend != "memory"
    assert classes & SCHEDULER == (SCHEDULER if scheduled else set())
