"""ToolChatAgent turn mechanics — streaming, context, tools, usage, errors.

The LLM never hits an API here: ``TestModel`` answers, or a
``FunctionModel`` where what reached the model is read.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace

from pydantic_ai import RunContext
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
import pytest

from app.core.config import settings
from app.services.ai.domains.chat.chat_kit import (
    ChatMessage,
    ChatScope,
    DeltaFrame,
    DoneFrame,
    ErrorFrame,
    StaticContextProvider,
    ToolChatAgent,
    compose_context,
    to_model_history,
)
from app.services.ai.domains.chat.chat_kit.agent import _tool_frame


class _BoomModel(TestModel):
    """A model whose streamed request fails cleanly (async CM that raises in
    ``__aenter__``), so we exercise the turn's error path without leaving an
    un-awaited coroutine warning."""

    def request_stream(self, *args, **kwargs):  # type: ignore[override]
        @asynccontextmanager
        async def _cm():
            raise RuntimeError("model exploded")
            yield  # unreachable; makes this an async generator

        return _cm()


@dataclass
class _Deps:
    subject_id: int


def _scope() -> ChatScope:
    return ChatScope(user_id="u1", surface="metrics")


def _agent(model: Model, **overrides):
    captured: dict = {}

    def recorder(*, action, model_name, usage, user_id, **extra):
        # ``**extra`` on purpose: the recorder is a seam, and the turn
        # hands it whatever it measured. A fixed signature here turns
        # every new measurement into a TypeError in the tests rather
        # than a missing column in the ledger.
        captured.update(
            action=action, model_name=model_name, usage=usage, user_id=user_id, **extra
        )
        return 0.0123

    agent = ToolChatAgent(
        model=model,
        model_name="claude-sonnet-5",
        instructions="You are a test persona.",
        deps_type=_Deps,
        action="chat:metrics",
        recorder=recorder,
        **overrides,
    )
    return agent, captured


async def _drain(agent, **kwargs):
    return [f async for f in agent.stream_turn(**kwargs)]


async def test_streams_deltas_then_done_with_answer() -> None:
    agent, _ = _agent(TestModel(custom_output_text="Downloads held steady."))
    frames = await _drain(
        agent, scope=_scope(), deps=_Deps(7), message="how are downloads?"
    )
    deltas = [f for f in frames if isinstance(f, DeltaFrame)]
    done = [f for f in frames if isinstance(f, DoneFrame)]
    assert len(done) == 1
    # The done frame is terminal (last) and carries the full answer.
    assert isinstance(frames[-1], DoneFrame)
    assert done[0].answer == "Downloads held steady."
    assert "".join(d.text for d in deltas) == "Downloads held steady."


async def test_the_turn_is_timed_and_its_tool_calls_counted() -> None:
    """What the ledger could not show: how long the person waited, and
    how much work the turn did. Both were computed and dropped -
    ``duration_ms`` was passed to a model with no such column, and the
    tool count only ever reached the UI frame."""
    agent, captured = _agent(TestModel(custom_output_text="ok"))
    await _drain(agent, scope=_scope(), deps=_Deps(7), message="q")

    assert captured["duration_ms"] is not None
    assert captured["duration_ms"] > 0, "a turn cannot take no time at all"
    # Zero tools is a measurement; None would mean nobody counted.
    assert captured["tool_calls"] == 0


async def test_records_usage_via_injected_recorder() -> None:
    agent, captured = _agent(TestModel(custom_output_text="ok"))
    frames = await _drain(agent, scope=_scope(), deps=_Deps(7), message="q")
    done = frames[-1]
    assert isinstance(done, DoneFrame)
    # Real token counts flow from the streaming result through the ledger path.
    assert done.usage["input_tokens"] > 0
    assert done.usage["output_tokens"] > 0
    assert done.cost_usd == 0.0123
    assert captured["action"] == "chat:metrics"
    assert captured["user_id"] == "u1"
    assert captured["usage"] == done.usage


def test_compose_context_wraps_blocks_as_reference_data() -> None:
    block = compose_context([("briefing", "TODAY: 42 downloads")])
    assert block is not None
    assert '<context name="briefing">' in block
    assert "TODAY: 42 downloads" in block
    # Nothing to add -> None, so the run carries no extra instructions block.
    assert compose_context([]) is None


async def test_a_turn_sends_the_model_its_context_and_its_history() -> None:
    sent: list[ModelMessage] = []

    async def heard(messages: list[ModelMessage], _: AgentInfo) -> AsyncIterator[str]:
        sent.extend(messages)
        yield "ok"

    agent, _ = _agent(
        FunctionModel(stream_function=heard),
        context_providers=[StaticContextProvider("briefing", "TODAY: 42 downloads")],
    )
    frames = await _drain(
        agent,
        scope=_scope(),
        deps=_Deps(7),
        message="follow up",
        history=[ChatMessage("user", "first"), ChatMessage("assistant", "reply")],
    )

    assert isinstance(frames[-1], DoneFrame)
    assert [part.content for m in sent for part in m.parts] == [
        "first",
        "reply",
        "follow up",
    ]
    assert "TODAY: 42 downloads" in (sent[-1].instructions or "")


async def test_tool_calls_are_counted() -> None:
    async def lookup(ctx: RunContext[_Deps], key: str) -> str:
        """Look up a value for a key."""
        return f"val-{key}-{ctx.deps.subject_id}"

    agent, _ = _agent(TestModel(call_tools=["lookup"]), tools=[lookup])
    frames = await _drain(agent, scope=_scope(), deps=_Deps(9), message="q")
    done = frames[-1]
    assert isinstance(done, DoneFrame)
    assert done.tool_calls == 1


async def test_model_failure_becomes_error_frame_and_records_no_usage() -> None:
    agent, captured = _agent(_BoomModel())
    frames = await _drain(agent, scope=_scope(), deps=_Deps(7), message="q")
    assert len(frames) == 1
    assert isinstance(frames[0], ErrorFrame)
    assert "went wrong" in frames[0].message.lower()
    assert captured == {}


def test_to_model_history_alternates_request_response() -> None:
    from pydantic_ai.messages import ModelRequest, ModelResponse

    history = to_model_history(
        [
            ChatMessage("user", "hi"),
            ChatMessage("assistant", "hello"),
            ChatMessage("user", "and now?"),
        ]
    )
    assert [type(m).__name__ for m in history] == [
        "ModelRequest",
        "ModelResponse",
        "ModelRequest",
    ]
    assert isinstance(history[0], ModelRequest)
    assert isinstance(history[1], ModelResponse)


def test_a_step_reads_as_the_chat_trail_does(monkeypatch: pytest.MonkeyPatch) -> None:
    """With calls hidden (``AI_CHAT_SHOW_CALLS``), the frame says what the
    step is doing, as the chat's own trail does (``trail_label``)."""
    monkeypatch.setattr(settings, "AI_CHAT_SHOW_CALLS", False)
    script = "# The AI service's wiring\nfound = await ontology()"
    call = SimpleNamespace(
        part=SimpleNamespace(tool_name="run_code", args={"code": script})
    )

    assert _tool_frame(call).label == "The AI service's wiring"  # type: ignore[arg-type]
