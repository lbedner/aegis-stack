"""build_chat_agent hydrates a working ToolChatAgent from an AgentConfig.

Lives in the chat_kit test package: hydration targets the pydantic-ai
loop, and this directory is what langchain-framework and memory-backend
stacks prune.
"""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic_ai.models.test import TestModel

from app.services.ai.domains.chat.agent_loader import build_chat_agent
from app.services.ai.domains.chat.chat_kit import ChatScope, DoneFrame, ToolChatAgent
from tests.services.ai._agents import agent_config


@dataclass
class _Deps:
    subject_id: int


def _built(
    call_tools: list[str] | Literal["all"] = "all", **overrides: object
) -> ToolChatAgent[Any]:
    return build_chat_agent(
        agent_config(**overrides),
        model=TestModel(call_tools=call_tools, custom_output_text="ok"),
        model_name="test-model",
        deps_type=_Deps,
        recorder=lambda **kwargs: 0.0,
    )


async def _drain(agent: object, message: str) -> list[object]:
    return [
        f
        async for f in agent.stream_turn(  # type: ignore[attr-defined]
            scope=ChatScope(user_id="u1", surface="test"),
            deps=_Deps(1),
            message=message,
        )
    ]


async def test_config_tools_run_in_the_loop(registered_lookup: str) -> None:
    """An agent hydrated from config calls its DB-granted tools."""
    agent = _built(tool_names=(registered_lookup,), call_tools=[registered_lookup])

    frames = await _drain(agent, "q")

    done = frames[-1]
    assert isinstance(done, DoneFrame)
    assert done.tool_calls == 1


def test_module_scope_wires_a_context_provider() -> None:
    """An agent config with modules gets the module provider automatically."""
    from app.services.ai.domains.chat.module_context import ContextModuleProvider

    agent = _built(context_modules=("diet", "house-rules"))

    providers = agent._providers  # noqa: SLF001 - wiring check, not behavior
    assert any(isinstance(p, ContextModuleProvider) for p in providers)


def test_no_modules_means_no_module_provider() -> None:
    """Module-less agents keep a provider set identical to pre-port."""
    agent = _built()

    assert agent._providers == ()  # noqa: SLF001 - wiring check, not behavior


async def test_unknown_config_tool_degrades_to_a_working_agent() -> None:
    """A stale tool name in the DB must not break hydration or the turn."""
    agent = _built(tool_names=("ghost-tool",))

    frames = await _drain(agent, "q")

    done = frames[-1]
    assert isinstance(done, DoneFrame)
    assert done.answer == "ok"
