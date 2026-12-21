"""ToolChatAgent — streaming tool-calling chat over pydantic-ai.

GENERIC. Wraps a pydantic-ai ``Agent`` with the chat kit's contracts: per-turn
context providers, a bounded tool loop, exact usage capture through the shared
ledger, and a frame-based streaming output. A caller supplies the model, a
frozen persona (``instructions``), tools, a deps type, and context providers;
the kit owns the turn mechanics.

Cache-aware turn shape: the persona is the constructor ``instructions``; the
per-turn context blocks are appended as RUN instructions (pydantic-ai appends
them after the constructor's), so the whole system block is persona + context
— stable bytes whenever the context is stable, which a provider cache
breakpoint serves at ~0.1x. Prior turns ride ``message_history`` (append-only,
caches incrementally); the current prompt is the user's plain message. Editing
the system prompt with *volatile* content every turn — what the template's
CLI chat does with health/usage snapshots — is what busts a cache; stable
context in the system block is what feeds one.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
import inspect
import json
import time
from typing import Any, Generic, TypeVar

from pydantic_ai import Agent
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    UserPromptPart,
)
from pydantic_ai.run import AgentRunResultEvent
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from app.core.chat_transcript import as_markers, card_component, trail_label
from app.core.log import logger
from app.services.ai.domains.chat.user_memory import memory_user
from app.services.ai.domains.spend.recording import (
    chat_action,
    extract_usage,
    record_usage,
)

from .context import ContextProvider, compose_context, gather_context
from .models import (
    CardFrame,
    ChatMessage,
    ChatScope,
    DeltaFrame,
    DoneFrame,
    ErrorFrame,
    StreamFrame,
    ToolFrame,
)


def to_model_history(messages: Sequence[ChatMessage]) -> list[ModelMessage]:
    """Convert stored ``(role, content)`` turns to pydantic-ai message history.

    User turns become ``ModelRequest``, assistant turns ``ModelResponse``.
    The kit stays model-agnostic in its stored form; this is the one place
    that speaks the provider's message shape.
    """
    history: list[ModelMessage] = []
    for msg in messages:
        if msg.role == "user":
            history.append(ModelRequest(parts=[UserPromptPart(content=msg.content)]))
        else:
            history.append(ModelResponse(parts=[TextPart(content=msg.content)]))
    return history


# ``TypeVar`` + ``Generic`` rather than PEP 695 ``class Foo[DepsT]`` so the
# generated project imports on Python 3.11 (the template's floor).
DepsT = TypeVar("DepsT")

# Per-turn budgets. Chat stays briefing-first and snappy: the tool calls a
# turn may make. Code mode's loop is script -> observe -> script, so its
# budget must cover a real investigation without letting a runaway loop
# stack latency forever: sixteen scripts, counted as the model's own moves,
# since each is a full model turn and a script's lookups are millisecond
# reads. Counted as tool calls, one script reading eighteen parts ended its
# turn with no answer.
DEFAULT_TOOL_CALLS_LIMIT = 4
CODE_MODE_SCRIPTS_LIMIT = 16


def turn_limits(code_mode: bool, tool_calls_limit: int | None = None) -> UsageLimits:
    """A turn's limits, for every runtime that runs one (this kit, the chat
    page's ``stream_chat``): ``tool_calls_limit`` where given, else code
    mode's scripts (and the answer after them) or chat's tool calls."""
    if tool_calls_limit is not None:
        return UsageLimits(tool_calls_limit=tool_calls_limit)
    if code_mode:
        return UsageLimits(request_limit=CODE_MODE_SCRIPTS_LIMIT + 1)
    return UsageLimits(tool_calls_limit=DEFAULT_TOOL_CALLS_LIMIT)


class ToolChatAgent(Generic[DepsT]):
    """A reusable streaming chat agent with context, tools, and cost control."""

    def __init__(
        self,
        *,
        model: Any,
        model_name: str,
        instructions: str,
        deps_type: type[DepsT],
        tools: Sequence[Any] = (),
        context_providers: Sequence[ContextProvider[DepsT]] = (),
        model_settings: ModelSettings | None = None,
        usage_limits: UsageLimits | None = None,
        action: str = chat_action("generic"),
        recorder: Callable[..., float | Awaitable[float]] = record_usage,
        capabilities: Sequence[Any] = (),
        name: str | None = None,
    ) -> None:
        """
        Args:
            model: A pydantic-ai model (string id or model instance). Tests
                inject ``TestModel`` / ``FunctionModel`` for a no-API seam.
            model_name: The ledger/pricing name for usage rows.
            instructions: The frozen persona prompt (stays cacheable).
            deps_type: The type of the caller's deps object (tools + providers
                receive it); the kit never inspects it.
            tools: pydantic-ai tools (plain callables or ``Tool`` instances).
            context_providers: Per-turn "what's true now" blocks.
            usage_limits: The turn's limits (``turn_limits``);
                chat's tool calls where none are given.
            action: Ledger action family for these turns (e.g. "chat:metrics").
            recorder: Usage-recording hook; injected in tests to assert cost.
            name: Agent name stamped on traces (``gen_ai.agent.name``), so
                instrumented runs group per agent on observability views.
            capabilities: pydantic-ai capabilities (e.g. code mode). Passed to
                the ``Agent`` only when non-empty, so stacks pinned to
                pre-capability pydantic-ai versions never see the kwarg.
        """
        agent_kwargs: dict[str, Any] = {}
        if capabilities:
            agent_kwargs["capabilities"] = list(capabilities)
        self._agent: Agent[DepsT] = Agent(
            model,
            name=name,
            instructions=instructions,
            deps_type=deps_type,
            tools=list(tools),
            model_settings=model_settings,
            **agent_kwargs,
        )
        self._model_name = model_name
        self._providers = tuple(context_providers)
        self._limits = usage_limits or turn_limits(code_mode=False)
        self._action = action
        self._recorder = recorder

    async def stream_turn(
        self,
        *,
        scope: ChatScope,
        deps: DepsT,
        message: str,
        history: Sequence[ChatMessage] = (),
    ) -> AsyncIterator[StreamFrame]:
        """Run one turn, yielding delta frames then a terminal done/error frame.

        The caller owns gating and persistence: gate + budget-check before
        calling this (emit ``BlockedFrame`` yourself), and persist the
        ``DoneFrame.answer`` + usage after it drains. The kit owns context
        assembly, the bounded tool loop, streaming, and usage recording.
        """
        blocks = await gather_context(self._providers, deps)
        run_instructions = compose_context(blocks)
        model_history = to_model_history(history)

        answer_parts: list[str] = []
        try:
            # Event-based streaming rather than ``run_stream``: the event
            # stream crosses tool boundaries, so a model that narrates
            # before calling a tool keeps streaming after the tool returns
            # instead of the early text ending the turn.
            result: Any = None
            # Wall clock for the whole turn, tool pauses included: what a
            # person waited, not what the model spent thinking.
            started = time.perf_counter()
            # Bind the turn's identity so a save_memory call mid-stream
            # knows whose fact it is and the ledger groups its tool calls;
            # the kit is generic over a deps type it never inspects, so
            # there is nowhere on deps to hang it.
            with memory_user(
                scope.user_id,
                owner_user_id=scope.owner_user_id,
                agent_slug=getattr(self._agent, "name", None),
                conversation_id=scope.conversation_id,
            ):
                async with self._agent.run_stream_events(
                    message,
                    instructions=run_instructions,
                    deps=deps,
                    message_history=model_history,
                    usage_limits=self._limits,
                ) as events:
                    async for event in events:
                        delta = ""
                        if isinstance(event, PartStartEvent) and isinstance(
                            event.part, TextPart
                        ):
                            delta = event.part.content
                        elif isinstance(event, PartDeltaEvent) and isinstance(
                            event.delta, TextPartDelta
                        ):
                            delta = event.delta.content_delta
                        elif isinstance(event, AgentRunResultEvent):
                            result = event.result
                        elif isinstance(event, FunctionToolCallEvent):
                            yield _tool_frame(event)
                        elif isinstance(event, FunctionToolResultEvent):
                            cards = _card_frame(event)
                            if cards is not None:
                                yield cards
                        if delta:
                            answer_parts.append(delta)
                            yield DeltaFrame(delta)
                    usage = extract_usage(result) if result is not None else {}
                    tool_calls = _count_tool_calls(result) if result is not None else 0
        except Exception as exc:  # noqa: BLE001 - surface as a frame, never raise
            logger.warning(
                "chat turn failed",
                surface=scope.surface,
                user_id=scope.user_id,
                error=str(exc),
            )
            yield ErrorFrame("Something went wrong answering that. Please try again.")
            return

        answer = "".join(answer_parts)
        # The ledger write is async (spend.recording); a test's recorder
        # may be a plain function returning the cost.
        cost = self._recorder(
            action=self._action,
            model_name=self._model_name,
            usage=usage,
            user_id=scope.user_id,
            duration_ms=(time.perf_counter() - started) * 1000,
            tool_calls=tool_calls,
        )
        if inspect.isawaitable(cost):
            cost = await cost
        yield DoneFrame(
            answer=answer, usage=usage, cost_usd=cost, tool_calls=tool_calls
        )


def _tool_frame(event: FunctionToolCallEvent) -> ToolFrame:
    """A tool-call event as the frame the UI captions the pause with.

    Arguments arrive as a JSON string or an already-parsed mapping
    depending on the provider, so both are normalised to the string the
    shared label builder expects.
    """
    part = event.part
    raw = getattr(part, "args", "")
    if isinstance(raw, str):
        args = raw
    elif raw is None:
        args = ""
    else:
        try:
            args = json.dumps(raw, default=str)
        except (TypeError, ValueError):
            args = str(raw)
    name = str(getattr(part, "tool_name", "") or "")
    return ToolFrame(tool=name, args=args, label=trail_label(name, args))


def _card_frame(event: FunctionToolResultEvent) -> CardFrame | None:
    """The approval cards a finished tool call proposed or listed, if any."""
    part = event.part
    name = str(getattr(part, "tool_name", "") or "")
    markers = as_markers(card_component(name, getattr(part, "content", None)))
    return CardFrame(markers=markers) if markers else None


def _count_tool_calls(result: Any) -> int:
    """Best-effort count of tool calls made this turn, for observability.

    Reads the run's messages for tool-call parts; degrades to 0 rather than
    raising, since it only feeds a telemetry field on the done frame.
    """
    try:
        messages = result.all_messages()
    except Exception:
        return 0
    count = 0
    for message in messages:
        for part in getattr(message, "parts", ()):
            if type(part).__name__ == "ToolCallPart":
                count += 1
    return count
