"""Each process traces what it runs: only the web process builds the UI, and
the scheduler and the worker announced tracing it on every boot."""

import ast

import pytest

from tests.core._compose import assigned, render

UI = "app.components.frontend"


@pytest.mark.parametrize(
    ("module", "traces_it"),
    [
        ("app/integrations/main.py.jinja", True),
        ("app/entrypoints/scheduler.py.jinja", False),
        ("app/entrypoints/worker.py.jinja", False),
    ],
)
def test_the_web_process_alone_traces_the_ui(module: str, traces_it: bool) -> None:
    parts = ("worker", "scheduler", "observability")
    answers = {f"include_{part}": True for part in parts}
    [call] = [
        node
        for node in ast.walk(ast.parse(render(module, **answers)))
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) == "install_auto_tracing"
    ]
    assert (UI in [ast.literal_eval(each) for each in call.args]) is traces_it
    # What every process traces does not have it either.
    tracing = "app/components/backend/middleware/logfire_tracing.py.jinja"
    shared = assigned(render(tracing, **answers), "SERVICE_MODULES")
    assert shared and UI not in ast.unparse(shared)
