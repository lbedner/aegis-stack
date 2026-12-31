"""An agent's tools: names resolved from the core registry.

The registry's own contract (registration, effects, what MCP may serve)
is tested in ``tests/core/test_tools.py``.

``resolve_tools`` hands back instrumented callables, not the registered
objects themselves: every call is wrapped for the tool-call ledger on the
way out. So resolution is asserted on what the wrapper wraps, which is also
what the model sees as the tool.
"""

from collections.abc import Callable
import inspect
from typing import Any
from unittest.mock import MagicMock

from pydantic import BaseModel
import pytest

from app.core.steps import watching
from app.core.tools import ADMIN_ONLY, Refused, acting_as, register_tool
from app.services.ai.domains.chat import tools as tools_module
from app.services.ai.domains.chat.tools import resolve_tools

pytestmark = pytest.mark.usefixtures("clean_registry")


def granted(*tools: Callable[..., Any], **said: Any) -> list[Callable[..., Any]]:
    """The tools as an agent is handed them, each registered as a read under
    its own name (``said``: what else it is registered with)."""
    for tool in tools:
        register_tool(tool.__name__, tool, effect="read", **said)
    return resolve_tools([tool.__name__ for tool in tools])


def first(text: str) -> str:
    """First tool."""
    return text


def second(text: str) -> str:
    """Second tool."""
    return text


def test_the_names_become_their_tools_in_order_an_unknown_one_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A DB row naming a missing callable degrades, never crashes; said, or
    an ignored tool row would be undebuggable."""
    warned = MagicMock()
    monkeypatch.setattr(tools_module.logger, "warning", warned)
    granted(second, first)

    resolved = resolve_tools(["first", "missing-tool", "second"])

    assert [inspect.unwrap(tool) for tool in resolved] == [first, second]
    warned.assert_called_once()
    assert warned.call_args.kwargs["tool_name"] == "missing-tool"


async def peek() -> str:
    """An admin's tool."""
    return "the logs"


async def test_an_admin_tool_answers_only_an_admin() -> None:
    """Chat checks a tool's ``admin`` as MCP does, at the call: an agent
    granted it serves whoever is chatting, admin or not."""
    (tool,) = granted(peek, admin=True)

    with acting_as(None, "assistant", admin=False):
        assert await tool() == Refused(error=ADMIN_ONLY)
    with acting_as(None, "assistant", admin=True):
        assert await tool() == "the logs"


async def strict(component: str) -> str:
    """A tool refusing an argument it does not know, naming the known."""
    raise ValueError(f"No component {component!r}; known: backend")


def strict_sync(component: str) -> str:
    """The same, not async."""
    raise ValueError(f"No component {component!r}; known: backend")


async def test_a_refused_argument_is_the_models_to_correct() -> None:
    """A tool's ValueError is its answer, so the model asks again: raised,
    it ended a whole live call (2026-10-17, ``health("service:documents")``)."""
    tool, sync_tool = granted(strict, strict_sync)

    told = Refused(error="ValueError: No component 'x'; known: backend")
    assert await tool(component="x") == told
    assert sync_tool(component="x") == told


async def test_each_call_is_a_step_for_whoever_is_watching() -> None:
    """Heard where the call runs, not where the model asked for it: a read
    run inside a code-mode script is a step too, as its tool says it, then
    the call itself, for a trail that shows it."""
    (tool,) = granted(strict, doing="Checking the part")
    (sync_tool,) = granted(strict_sync)
    steps: list[tuple[Any, ...]] = []

    with watching(lambda *step: steps.append(step)):
        await tool(component="x")
        sync_tool(component="x")

    assert steps == [
        ("Checking the part", "strict", {"component": "x"}),
        ("Strict sync", "strict_sync", {"component": "x"}),
    ]


async def test_a_step_is_the_call_as_written_not_its_defaults() -> None:
    """The trail showed ``transactions(payee=None, ..., limit=10)`` live
    for a script's ``transactions(limit=10)``: a default filled in is not
    an argument given."""

    async def listed(limit: int = 50, payee: str | None = None) -> str:
        return ""

    (tool,) = granted(listed)
    told: list[Any] = []

    with watching(lambda _doing, _name, args: told.append(args)):
        await tool(limit=10, payee=None)

    assert told == [{"limit": 10}]


class Spend(BaseModel):
    spent_cents: int


async def spend_model() -> Spend:
    """A tool handing back a model."""
    return Spend(spent_cents=88_202)


def spend_dict() -> dict[str, int]:
    """A tool handing back a dict, not async."""
    return {"spent_cents": 88_202}


async def test_a_tools_money_reaches_the_model_in_dollars_too() -> None:
    """Every tool's return passes this seam, natively or inside a script:
    its cents get their dollars, model or dict alike."""
    model_tool, dict_tool = granted(spend_model, spend_dict)

    dollared = {"spent_cents": 88_202, "spent_usd": "$882.02"}
    assert await model_tool() == dollared
    assert dict_tool() == dollared
