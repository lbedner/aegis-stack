"""Declaring a tool is what grants it, and its effect is a decision.

A plugin's ``tools.py`` registers its tools by convention, and
``AgentToolWiring(name, effect)`` in its spec travels with the answers: to the
agent's grants, the MCP grant list, and the effects the project's own suite
expects. A tool registered but not declared fails that suite.
"""

from typing import Any

import pytest

from aegis.core.plugins.composer import serialize_plugin_to_answer
from aegis.core.plugins.spec import AgentToolWiring, PluginWiring
from tests._plugins import plugin
from tests.core._compose import render


def _wiring(effect: str) -> PluginWiring:
    return PluginWiring(agent_tools=[AgentToolWiring("echo", effect)])


@pytest.mark.parametrize("effect", ["maybe", "READ", "", "delete"])
def test_an_unknown_effect_is_refused(effect: str) -> None:
    with pytest.raises(ValueError, match="effect"):
        plugin(wiring=_wiring(effect))


@pytest.mark.parametrize(
    ("file", "answers", "said"),
    [
        (
            "app/services/ai/domains/chat/agent_loader.py.jinja",
            {"include_ai": True},
            ['"echo",'],
        ),
        # Beside the stack's own, on the one line.
        ("app/core/config.py.jinja", {"include_mcp": True}, ['"ontology"', '"echo"']),
        ("tests/core/test_tools.py.jinja", {}, ['"echo": "writes",']),
    ],
)
def test_the_declared_tool_is_granted_and_its_effect_expected(
    file: str, answers: dict[str, Any], said: list[str]
) -> None:
    declared = serialize_plugin_to_answer(plugin(wiring=_wiring("writes")))
    # The answers of a project that had its plugin before tools were declared.
    older = {"name": "scraper", "wiring": {"routers": [], "health_checks": []}}
    bare, old, new = (
        render(file, _plugins=plugins, **answers).splitlines()
        for plugins in ([], [older], [declared])
    )
    assert old == bare
    (line,) = [line for line in new if '"echo"' in line and line not in bare]
    assert all(each in line for each in said)
