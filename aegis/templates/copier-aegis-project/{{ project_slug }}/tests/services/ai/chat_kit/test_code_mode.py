"""Code mode: capabilities plumb through the kit into the pydantic-ai Agent.

Lives in the chat_kit test package: capabilities target the pydantic-ai
loop, and this directory is what langchain-framework and memory-backend
stacks prune.
"""

from collections.abc import Callable, Generator
from dataclasses import dataclass
from functools import partial
import json
from typing import Any

from pydantic import BaseModel, TypeAdapter, create_model
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.models.test import TestModel
import pytest

from app.core.tools import Refused, register_tool, unregister_tool
from app.services.ai.domains.chat.agent_loader import AgentConfig, build_chat_agent
from app.services.ai.domains.chat.chat_kit import (
    ChatScope,
    DeltaFrame,
    DoneFrame,
    ErrorFrame,
    ToolChatAgent,
)
import app.services.ai.domains.chat.chat_kit.agent as kit_agent
from app.services.ai.domains.chat.chat_kit.run_code_guard import as_answered
from tests.services.ai._agents import agent_config


@dataclass
class _Deps:
    subject_id: int


class _RecordingAgent:
    """Stands in for pydantic_ai.Agent; records constructor kwargs."""

    captured: dict[str, Any] = {}

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        type(self).captured = dict(kwargs)


class _FakeCapability:
    """Opaque capability object; the kit must not inspect it."""


@pytest.fixture
def recording_agent(monkeypatch: pytest.MonkeyPatch) -> Generator[type]:
    _RecordingAgent.captured = {}
    monkeypatch.setattr(kit_agent, "Agent", _RecordingAgent)
    yield _RecordingAgent


def _build(config: AgentConfig, **kwargs: Any) -> Any:
    return build_chat_agent(
        config,
        model=TestModel(),
        model_name="test",
        deps_type=_Deps,
        **kwargs,
    )


def _kit(**kwargs: Any) -> Any:
    return ToolChatAgent(
        model=TestModel(),
        model_name="test",
        instructions="persona",
        deps_type=_Deps,
        **kwargs,
    )


@pytest.mark.parametrize("build", [_kit, partial(_build, agent_config())])
def test_capabilities_reach_the_agent(
    recording_agent: type, build: Callable[..., Any]
) -> None:
    cap = _FakeCapability()

    build(capabilities=[cap])

    assert recording_agent.captured.get("capabilities") == [cap]


def test_kit_omits_capabilities_when_none_given(recording_agent: type) -> None:
    """No capabilities -> the kwarg is not sent at all (old-version safety)."""
    _kit()
    assert "capabilities" not in recording_agent.captured


def test_the_agent_is_named_for_telemetry(recording_agent: type) -> None:
    """The name lands on the pydantic-ai Agent (gen_ai.agent.name in
    traces): the one given the kit, a built agent's its slug."""
    _kit(name="support")
    assert recording_agent.captured.get("name") == "support"

    _build(agent_config(slug="finance-assistant"))
    assert recording_agent.captured.get("name") == "finance-assistant"


def _caps_by_type(recording_agent: type) -> dict[str, Any]:
    """Capabilities keyed by every class in their MRO, so a guarding
    subclass still answers to its harness base name."""
    caps = recording_agent.captured.get("capabilities") or []
    return {base.__name__: cap for cap in caps for base in type(cap).__mro__}


def test_code_mode_config_grants_scoped_code_execution(
    recording_agent: type,
) -> None:
    """A code_mode row yields a CodeMode capability scoped to granted tools."""
    _build(agent_config(code_mode=True, tool_names=("lookup", "quote")))

    caps = _caps_by_type(recording_agent)
    assert list(caps["CodeMode"].tools) == ["lookup", "quote"]


def test_code_mode_config_caps_run_code_output_only(
    recording_agent: type,
) -> None:
    """Code mode's cap scopes to run_code alone: the sandbox must receive
    every dispatched tool's full payload (slicing it in code is the whole
    point); only the surface that reaches the model gets clamped."""
    _build(agent_config(code_mode=True, tool_names=("lookup",)))

    limits = _caps_by_type(recording_agent)["ToolOutputLimits"]
    assert limits.tools == ["run_code"]


def test_tool_granted_config_caps_all_tool_output_without_code_mode(
    recording_agent: type,
) -> None:
    """Plain tool grants cap every tool - a direct tool call returns
    straight into the model's context."""
    _build(agent_config(tool_names=("lookup",)))

    caps = _caps_by_type(recording_agent)
    assert caps["ToolOutputLimits"].tools == "all"
    assert "CodeMode" not in caps


def test_code_mode_raises_the_default_tool_call_budget(
    recording_agent: type,
) -> None:
    """The script -> observe -> script loop needs more turns than chat's 4,
    counted as the model's own moves (sixteen scripts, then the answer): a
    script's lookups are not moves."""
    kit = _build(agent_config(code_mode=True))

    assert kit._limits.request_limit == 17
    assert kit._limits.tool_calls_limit is None


def test_explicit_limit_wins_over_the_code_mode_default(
    recording_agent: type,
) -> None:
    kit = _build(agent_config(code_mode=True), tool_calls_limit=6)

    assert kit._limits.tool_calls_limit == 6


def test_plain_config_gets_no_capability_and_keeps_the_chat_budget(
    recording_agent: type,
) -> None:
    kit = _build(agent_config())

    assert "capabilities" not in recording_agent.captured
    assert kit._limits.tool_calls_limit == 4


# --- The live loop: scripts run in the sandbox, failures retry in-turn ----


@pytest.fixture
def looked_up() -> Generator[list[str]]:
    """``lookup``, noting each key it is run with."""
    ran: list[str] = []

    async def lookup(key: str) -> str:
        """Look up a value for a key."""
        ran.append(key)
        return f"val-{key}"

    register_tool("lookup", lookup, effect="read", replace=True)
    yield ran
    unregister_tool("lookup")


async def _turn(
    scripted: Callable[[Any, AgentInfo], Any],
    recorder: Callable[..., float] = lambda **_: 0.0,
) -> list[Any]:
    """The frames of one turn of a code-mode agent played by ``scripted``."""
    agent = build_chat_agent(
        agent_config(code_mode=True, tool_names=("lookup",)),
        model=FunctionModel(stream_function=scripted),
        model_name="scripted",
        deps_type=_Deps,
        recorder=recorder,
    )
    return [
        frame
        async for frame in agent.stream_turn(
            scope=ChatScope(user_id="u1", surface="test"),
            deps=_Deps(1),
            message="look up a for me",
        )
    ]


BROKEN_SCRIPT = '{"code": "v = await lookup(key=+broken"}'
FIXED_SCRIPT = '{"code": "v = await lookup(key=\\"a\\")\\nv"}'


async def test_failing_script_recovers_inside_one_turn(
    looked_up: list[str],
) -> None:
    """Bad script -> traceback -> corrected script -> answer, one turn."""
    requests: list[int] = []

    async def scripted(messages: Any, info: AgentInfo) -> Any:
        requests.append(len(messages))
        if len(requests) == 1:
            yield {0: DeltaToolCall(name="run_code", json_args=BROKEN_SCRIPT)}
        elif len(requests) == 2:
            yield {0: DeltaToolCall(name="run_code", json_args=FIXED_SCRIPT)}
        else:
            yield "the value is "
            yield "val-a"

    recorded: list[dict[str, Any]] = []

    def recorder(**kwargs: Any) -> float:
        recorded.append(kwargs)
        return 0.0

    frames = await _turn(scripted, recorder)

    assert isinstance(frames[-1], DoneFrame)
    assert frames[-1].answer == "the value is val-a"
    assert any(isinstance(f, DeltaFrame) for f in frames)
    assert len(requests) == 3  # broken script, fixed script, final answer
    assert len(recorded) == 1  # one usage row for the whole turn


async def test_preamble_before_a_tool_call_keeps_the_turn_alive(
    looked_up: list[str],
) -> None:
    """Narration before run_code must not end the turn (local models love
    "let me pull that together" before the tool call)."""
    requests: list[int] = []

    async def scripted(messages: Any, info: AgentInfo) -> Any:
        requests.append(len(messages))
        if len(requests) == 1:
            yield "On it. "
            yield {0: DeltaToolCall(name="run_code", json_args=FIXED_SCRIPT)}
        else:
            yield "the value is val-a"

    frames = await _turn(scripted)

    assert isinstance(frames[-1], DoneFrame)
    assert frames[-1].answer == "On it. the value is val-a"
    assert len(requests) == 2


async def test_class_valued_script_result_does_not_kill_the_turn(
    looked_up: list[str],
) -> None:
    """A script ending on ``type(x)`` makes run_code return a live Python
    class; the output cap must pass it through, not crash the turn."""

    async def scripted(messages: Any, info: AgentInfo) -> Any:
        if len(messages) == 1:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args='{"code": "v = await lookup(key=\\"a\\")\\ntype(v)"}',
                )
            }
        else:
            yield "it is a string"

    frames = await _turn(scripted)

    assert isinstance(frames[-1], DoneFrame)
    assert frames[-1].answer == "it is a string"


async def test_unrecoverable_script_surfaces_an_error_frame(
    looked_up: list[str],
) -> None:
    """A model that never fixes its script ends in ErrorFrame, not a raise."""

    async def hopeless(messages: Any, info: AgentInfo) -> Any:
        yield {0: DeltaToolCall(name="run_code", json_args=BROKEN_SCRIPT)}

    frames = await _turn(hopeless)

    assert isinstance(frames[-1], ErrorFrame)


def _union(*names: str) -> dict[str, Any]:
    class Leaf(BaseModel):
        name: str

    made: dict[str, type[BaseModel]] = {"Refused": Refused}
    for name in names:
        if name != "Refused":
            made[name] = create_model(
                name, leaf=(Leaf, ...), **{name.lower(): (str, ...)}
            )
    union: Any = made[names[0]]
    for name in names[1:]:
        union = union | made[name]
    return TypeAdapter(union).json_schema()


def test_a_merged_answer_keeps_what_its_shapes_refer_to() -> None:
    """A shape's own key may refer to another model by ``$ref``; merged,
    every one it names is still there, and the refusal is gone."""
    one, fills = as_answered(_union("Built", "Blocked", "Refused"))
    assert one is not None
    refs = {
        kind["$ref"].rpartition("/")[2]
        for kind in one["properties"].values()
        if "$ref" in kind
    }
    assert refs <= set(one["$defs"]) and "Refused" not in one["$defs"]
    assert set(one["required"]) == {"leaf", "built", "blocked"}
    assert fills == {"built": "", "blocked": ""}


def test_an_answer_that_is_only_a_refusal_is_left_as_it_is() -> None:
    from app.core.tools import Refused

    schema = {"anyOf": [Refused.model_json_schema()]}
    assert as_answered(schema) == (schema, {})


# --- A model asking the same thing again (2026-12-16) --------------------


async def test_the_same_script_again_is_not_run_and_the_turn_still_ends(
    looked_up: list[str],
) -> None:
    """A local Qwen sent one script 26 times in a turn, its answer the same
    each time. Asked again, the script's answer is the one it had, with word
    that it had it; a model asking forever still meets the turn's limit."""

    async def asks_forever(messages: Any, info: AgentInfo) -> Any:
        yield {0: DeltaToolCall(name="run_code", json_args=FIXED_SCRIPT)}

    frames = await _turn(asks_forever)

    assert looked_up == ["a"]
    assert not isinstance(frames[-1], DeltaFrame)  # the turn ended


async def test_a_scripts_lookups_do_not_count_as_moves(
    looked_up: list[str],
) -> None:
    """Asked which functions talk to a provider, she looped a lookup over
    eighteen of them in one script; counted as eighteen tool calls, the
    turn failed at its limit with no answer (2026-12-16)."""
    many = json.dumps(
        {"code": "for i in range(20):\n    await lookup(key=str(i))\nprint('ok')"}
    )

    async def scripted(messages: Any, info: AgentInfo) -> Any:
        if len(messages) == 1:  # the question alone: nothing run yet
            yield {0: DeltaToolCall(name="run_code", json_args=many)}
        else:
            yield "twenty read"

    frames = await _turn(scripted)

    assert len(looked_up) == 20
    assert "".join(f.text for f in frames if isinstance(f, DeltaFrame)) == "twenty read"


def test_chat_sandbox_rules_keep_full_text_and_mcp_omits_inapplicable_rules() -> None:
    from app.services.ai.domains.chat.code_mode import (
        MCP_SANDBOX_RULES,
        SANDBOX_RULES,
        with_sandbox_rules,
    )

    assert "its variables are still set" in SANDBOX_RULES
    assert "draw_card" in SANDBOX_RULES
    assert "its variables are still set" not in MCP_SANDBOX_RULES
    assert "draw_card" not in MCP_SANDBOX_RULES
    assert with_sandbox_rules("persona", code_mode=True) == f"persona\n\n{SANDBOX_RULES}"
    assert with_sandbox_rules("persona", code_mode=False) == "persona"
