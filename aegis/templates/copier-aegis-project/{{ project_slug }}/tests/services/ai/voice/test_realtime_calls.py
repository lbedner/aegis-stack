"""A live call: one path for every engine.

The agent is the brain: prompt, tools, code mode. The server sees every
event; each finished turn is saved into the conversation the way a typed
turn is (what was heard, what was said, the steps taken), and the call's
priced usage goes to the ledger.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    RealtimeInputSpeechEndEvent,
    RealtimeInputSpeechStartEvent,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    SpeechPartDelta,
    ToolCallPart,
    ToolReturnPart,
)
import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.ai.service import ai_service
from app.services.ai.domains.spend import calls
from app.services.ai.domains.spend import recording as usage_recording
from app.services.ai.domains.voice.call_turns import END_CALL, TurnLog, save_turn
from app.services.ai.domains.voice.live_engines import call_voice
from app.services.ai.domains.voice.realtime_calls import (
    CALL_TOOLS,
    RESUME_WINDOW,
    resumed,
)
from app.services.ai.models import AIProvider, MessageRole
from app.services.ai.models.llm import LLMUsage
from tests._session import opens
from tests._voice_catalog import seed_voice_catalog

USER = "7"


def _voice(
    voice: str | None = None,
    provider: str = "openai",
    speed: float = 1.0,
    style: str | None = None,
    writes: str | None = None,
) -> SimpleNamespace:
    """Settings sounding as a voice: hers (on ``provider``), her speed, her
    delivery, and how she words things (``writes``)."""
    return SimpleNamespace(
        TTS_PROVIDER=provider,
        TTS_VOICE=voice,
        TTS_SPEED=speed,
        TTS_INSTRUCTIONS=style,
        TTS_DELIVERY={"writes": writes} if writes else None,
    )


def _turn() -> list[object]:
    call = ToolCallPart(
        tool_name="run_code", args={"code": "await budget()"}, tool_call_id="t1"
    )
    result = ToolReturnPart(
        tool_name="run_code", content="{'net': -19939}", tool_call_id="t1"
    )
    return [
        PartEndEvent(
            index=0, part=SpeechPart(speaker="user", transcript="How much is left?")
        ),
        FunctionToolCallEvent(part=call),
        FunctionToolResultEvent(part=result),
        PartEndEvent(
            index=1,
            part=SpeechPart(speaker="assistant", transcript="You're $199.39 over."),
        ),
        RealtimeTurnCompleteEvent(),
    ]


async def _conversation(
    provider: AIProvider = AIProvider.GOOGLE, model: str = "gemini-3.8-live"
) -> Any:
    return await ai_service.conversation_manager.create_conversation(
        provider=provider, model=model, user_id=USER, surface="app"
    )


async def _the_row(session: AsyncSession) -> LLMUsage:
    """The ledger's one row; failing, every row it has, so a row written
    from outside the test says where it came from."""
    rows = (await session.exec(select(LLMUsage))).all()
    assert len(rows) == 1, [
        (r.id, r.action, r.model_id, r.conversation_id, r.user_id, r.timestamp)
        for r in rows
    ]
    return rows[0]


async def _hang_up(session: Any) -> None:
    """The person hangs up once the call is under way."""
    await asyncio.sleep(0)
    await session.close()


async def _call(
    ledger: AsyncSession,
    realtime: Any,
    conversation_id: str,
    model: str,
    **hooks: Any,
) -> Any:
    """A call driven to its end on the test's ledger; the person hangs up
    (``_hang_up``) unless ``alongside`` is given."""
    from app.services.ai.domains.voice.realtime_calls import drive

    hooks.setdefault("alongside", _hang_up)
    return await drive(
        ai_service,
        realtime,
        ledger=ledger,
        conversation_id=conversation_id,
        model=model,
        agent_slug="voice",
        user_id=USER,
        **hooks,
    )


async def _priced(session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    """What a driven call is priced against: the voice catalog, and the
    usage ledger on the test's session."""
    monkeypatch.setattr(usage_recording, "get_async_session", opens(session))
    await seed_voice_catalog(session)


# Saves a turn, then reads the conversation back to check it: two reads
# by construction, not a loop.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestATurn:
    def test_a_turn_is_what_you_said_what_she_said_and_her_steps(self) -> None:
        log = TurnLog()
        done = [log.observe(event) for event in _turn()]
        assert done == [False, False, False, False, True]
        turn = log.take()
        assert turn is not None
        heard, said, trace = turn
        assert (heard, said) == ("How much is left?", "You're $199.39 over.")
        assert [step["tool"] for step in trace] == ["run_code"]
        assert trace[0]["code"] == "await budget()"
        assert log.take() is None  # taken once

    def test_it_times_the_caller_stopping_to_the_first_word_back(self) -> None:
        """From the end of the caller's speech to the reply's first audio:
        what a caller waits. Speaking again starts the wait over; a
        provider that never says the caller stopped is not timed."""
        now = iter([1.0, 3.0, 4.4])
        log = TurnLog(clock=lambda: next(now))
        audio = PartDeltaEvent(
            index=1, delta=SpeechPartDelta(speaker="assistant", audio_chunk=b"hi")
        )
        for event in (
            RealtimeInputSpeechStartEvent(item_id="a"),
            RealtimeInputSpeechEndEvent(item_id="a"),  # 1.0, then they go on
            RealtimeInputSpeechStartEvent(item_id="b"),
            RealtimeInputSpeechEndEvent(item_id="b"),  # 3.0
            audio,  # 4.4
            audio,  # a later chunk is not the first word
        ):
            log.observe(event)

        assert log.first_word_ms == 1400
        untimed = TurnLog(clock=lambda: 9.0)
        untimed.observe(audio)
        assert untimed.first_word_ms is None

    def test_it_times_the_caller_stopping_to_the_turn_done(self) -> None:
        """How long the turn took, for its footer: from the end of the
        caller's speech to the reply's end, every step between."""
        now = iter([3.0, 95.5])
        log = TurnLog(clock=lambda: next(now))

        for event in (
            RealtimeInputSpeechStartEvent(item_id="a"),
            RealtimeInputSpeechEndEvent(item_id="a"),  # 3.0
            RealtimeTurnCompleteEvent(),  # 95.5
        ):
            log.observe(event)

        assert log.response_time_ms == 92_500

    def test_a_part_ended_twice_is_said_once(self) -> None:
        """#292: one reply was saved with its text twice, back to back - the
        same spoken part reported finished twice."""
        events = _turn()
        log = TurnLog()
        for event in [*events[:-1], events[-2], events[-1]]:
            log.observe(event)
        turn = log.take()

        assert turn is not None
        assert turn[1] == "You're $199.39 over."

    @pytest.mark.asyncio
    async def test_a_finished_turn_lands_in_the_conversation(self) -> None:
        conversation = await _conversation(AIProvider.OPENAI, "gpt-realtime-2.1")
        log = TurnLog()
        for event in _turn():
            log.observe(event)
        turn = log.take()
        assert turn is not None
        heard, said, trace = turn

        await save_turn(
            ai_service,
            conversation.id,
            heard,
            said,
            trace,
            model="gpt-realtime-2.1",
            provider="openai",
        )

        stored = await ai_service.get_conversation(conversation.id)
        user, reply = stored.messages[-2:]
        assert user.content == "How much is left?"
        assert reply.content == "You're $199.39 over."
        assert reply.metadata["tool_trace"][0]["tool"] == "run_code"
        assert reply.metadata["model"] == "gpt-realtime-2.1"


class TestHangingUp:
    """Every realtime call can end itself: a phrase to listen for is one
    the model can drop (Gemini said "Have a great day!"), a tool is not."""

    def test_every_call_carries_the_end_call_tool(self) -> None:
        tool = CALL_TOOLS.tools[END_CALL]
        assert "goodbye" in (tool.description or "")

    def test_ending_the_call_is_not_one_of_her_steps(self) -> None:
        log = TurnLog()
        part = ToolCallPart(tool_name=END_CALL, args={}, tool_call_id="e1")
        for event in (
            PartEndEvent(index=0, part=SpeechPart(speaker="user", transcript="Bye")),
            FunctionToolCallEvent(part=part),
            FunctionToolResultEvent(
                part=ToolReturnPart(tool_name=END_CALL, content="ok", tool_call_id="e1")
            ),
            RealtimeTurnCompleteEvent(),
        ):
            log.observe(event)
        turn = log.take()
        assert turn is not None and turn[2] == []


class TestACallKnowsWhoSheIs:
    """A realtime session sends the agent's INSTRUCTIONS, never its
    system_prompt - and her whole prompt is the system prompt. Every live
    call reached the model with the history and the tool list alone: no
    call manners, no change types (she said she could not change a payee,
    2026-10-01), no sandbox rules (she called propose inside run_code)."""

    @pytest.mark.asyncio
    async def test_her_prompt_leads_then_the_conversation(self) -> None:
        from pydantic_ai import Agent

        from app.services.ai.domains.voice.realtime_calls import call_instructions

        agent = Agent(
            "test", system_prompt="You are Illiana. `transaction.assign_payee`"
        )
        said = await call_instructions(agent, "User: hi\nAssistant: hello")

        assert said.startswith("You are Illiana.")
        assert "`transaction.assign_payee`" in said
        assert said.index("You are Illiana.") < said.index("User: hi")

    @pytest.mark.asyncio
    async def test_a_first_call_is_her_prompt_alone(self) -> None:
        from pydantic_ai import Agent

        from app.services.ai.domains.voice.realtime_calls import call_instructions

        assert await call_instructions(Agent("test", system_prompt="P"), "") == "P"

    @pytest.mark.asyncio
    async def test_a_call_is_built_the_way_a_typed_turn_is(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A call built her from the agent row alone: no context modules, no
        health, no saved memory. Asked how the database is set up, she
        reached for the ontology tool her app map answers (2026-10-16).
        A call and a typed turn build her through one function
        (``_build_turn``), for the caller, so each can do what the other
        can."""
        from app.services.ai.domains.chat import agent_loader

        built, realtime = await _built(
            monkeypatch, admin=True, owner_user_id=7, subject="42"
        )

        slug = agent_loader.default_agent_config().slug
        assert built == {
            "user_id": USER,
            "owner_user_id": 7,
            "subject": "42",
            "admin": True,
            "seeded": 0,  # only GPT-Live is seeded with past turns
            "slug": slug,
            "held": None,
        }
        assert realtime["toolsets"] == [CALL_TOOLS]  # she can hang up

    @pytest.mark.asyncio
    async def test_a_call_naming_no_agent_answers_as_the_one_held(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A conversation is held with one agent, and a call into it that
        names none answered as the default; it answers as the held one,
        and says which so ``drive`` binds the same."""
        built, realtime = await _built(monkeypatch, held="support")

        assert built["slug"] == realtime["slug"] == "support"
        assert built["held"] == "support"  # a call does not take the thread

    @pytest.mark.asyncio
    async def test_a_call_she_must_not_end_gives_her_no_way_to(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A meeting's live voice answers question after question: a "thanks"
        must not hang it up, so it has no ``end_call``."""
        _, realtime = await _built(monkeypatch, hang_up=False)

        assert realtime["toolsets"] == []

    @pytest.mark.asyncio
    async def test_a_local_chat_model_is_called_as_a_cascade(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """It has no realtime API: the agent's session runs on the app's own
        chain around it, and a realtime model is still called by name."""
        from app.services.ai.domains.voice.cascade.call import (
            CascadeRealtimeModel,
        )

        _, local = await _built(monkeypatch, model="ollama:qwen3.8:27b", chained=True)
        _, cloud = await _built(monkeypatch)

        assert isinstance(local["model"], CascadeRealtimeModel)
        assert local["model"].model_name == "qwen3.8:27b"
        assert cloud["model"] == "google:gemini-3.8-live"

    @pytest.mark.asyncio
    async def test_a_cloud_chat_model_is_chained_with_its_whole_turn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A cloud model thinking on the chain reads her whole turn (it is
        not minutes of local prefill)."""
        from app.core.config import settings
        from app.services.ai.domains.voice.cascade.call import (
            CascadeRealtimeModel,
        )

        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        built, chained = await _built(monkeypatch, model="openai:gpt-5.5", chained=True)

        assert isinstance(chained["model"], CascadeRealtimeModel)
        assert chained["model"].model_name == "gpt-5.5"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("model", ["openai:gpt-live-1", "google:gemini-3.8-live"])
    async def test_the_model_that_speaks_is_told_how_to_say_the_list(
        self, monkeypatch: pytest.MonkeyPatch, model: str
    ) -> None:
        """It speaks for itself, so it is told the pronunciation list with
        the call manners: GPT-Live's voice model takes them as its own (her
        prompt goes to the backend that does the work), every other engine
        ahead of her prompt."""
        _, realtime = await _built(
            monkeypatch, model=model, instructions="Keep it short."
        )

        told = (
            realtime["model_settings"].get("openai_live_instructions")
            or realtime["manners"]
        )
        assert told.startswith("Keep it short.")
        assert 'Say "Traefik" as "traffic".' in told

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("model", "hers", "provider"),
        [
            ("openai:gpt-live-1", "marin", "openai"),
            ("google:gemini-3.8-live", "Kore", "gemini"),
        ],
    )
    async def test_the_model_that_speaks_takes_her_delivery(
        self, monkeypatch: pytest.MonkeyPatch, model: str, hers: str, provider: str
    ) -> None:
        """Her style is hers on every engine: a model that speaks for
        itself is told it with the call manners (GPT-Live's voice as its
        own, every other engine ahead of her prompt), in her voice on her
        vendor."""
        voice = _voice(hers, provider, style="Warm, dry.")
        _, realtime = await _built(
            monkeypatch, model=model, instructions="Keep it short.", voice=voice
        )

        told = (
            realtime["model_settings"].get("openai_live_instructions")
            or realtime["manners"]
        )
        assert "Warm, dry." in told
        settings = realtime["model_settings"]
        spoken = settings.get("openai_voice") or settings.get("google_voice")
        assert spoken == hers

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("model", "chained"),
        [
            ("ollama:qwen3.8:27b", True),
            ("openai:gpt-live-1", False),
            ("google:gemini-3.8-live", False),
        ],
    )
    async def test_the_model_that_writes_her_words_is_told_how_she_words_them(
        self, monkeypatch: pytest.MonkeyPatch, model: str, chained: bool
    ) -> None:
        """A chain's thinking model wrote in its own English while a British
        clone said it (2026-12-08): the model that writes what she says, on
        every engine, is told how she words things with the call manners."""
        from app.services.ai.domains.voice.delivery import DIALS

        _, realtime = await _built(
            monkeypatch,
            model=model,
            chained=chained,
            instructions="Keep it short.",
            voice=_voice("marin", writes="british"),
        )

        assert DIALS["writes"]["british"] in realtime["manners"]

    @pytest.mark.asyncio
    async def test_gpt_lives_voice_hears_the_thread_as_the_turns_it_was(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Told only the manners, GPT-Live's voice made answers up
        (2026-11-16); given the thread in its instructions, 48k characters
        of it buried them, and it said "lemme pull that up" and handed
        nothing off (2026-11-22). It is seeded with the thread as past
        turns, its instructions the manners; the backend's prompt keeps
        the thread as every engine's does."""
        _, realtime = await _built(
            monkeypatch,
            model="openai:gpt-live-1.1",
            instructions="Keep it short.",
            voice_instructions="Hand off what you cannot answer.",
            history="User: how is the browser built?",
            thread=[
                (MessageRole.USER, "how is the browser built?"),
                (MessageRole.ASSISTANT, "On htmx."),
            ],
        )

        told = realtime["model_settings"]["openai_live_instructions"]
        assert told.startswith("Keep it short.")
        assert "Hand off what you cannot answer." in told
        assert "how is the browser built?" not in told
        asked, answered = realtime["message_history"]
        assert asked.parts[0].content == "how is the browser built?"
        assert answered.parts[0].content == "On htmx."
        assert "how is the browser built?" in realtime["instructions"]

    @pytest.mark.asyncio
    async def test_gpt_lives_backend_is_told_it_is_on_a_call(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its backend writes what the voice says. Told nothing, it answered
        as typed and the voice read that out (2026-11-30): it takes the
        call's section, not the voice's own manners, at the call length,
        which the voice is told too."""
        _, realtime = await _built(
            monkeypatch, model="openai:gpt-live-1", instructions="Keep it short."
        )

        assert realtime["manners"] == "Keep it short."
        assert realtime["answer_section"] == CALL_LENGTH
        told = realtime["model_settings"]["openai_live_instructions"]
        assert told.endswith(CALL_LENGTH)

    @pytest.mark.asyncio
    async def test_a_call_without_instructions_is_still_heard(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An engine whose instructions were cleared still answers at the
        call length: being on a call, not its manners, sets it."""
        _, realtime = await _built(monkeypatch, model="openai:gpt-live-1")

        assert realtime["manners"] is None
        assert realtime["answer_section"] == CALL_LENGTH

    @pytest.mark.asyncio
    async def test_gpt_live_holds_its_filler_until_a_wait_is_long(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Asked at once (OpenAI's default) for a word while its backend
        works, GPT-Live's voice opened a call "Hi again - what Hi, good to
        have you back" (2026-11-29). Pydantic AI has no setting for the
        delay, so the call's model adds it to the session it starts."""
        from app.services.ai.domains.voice import gpt_live

        _, live = await _built(monkeypatch, model="openai:gpt-live-1")
        _, other = await _built(monkeypatch, model="google:gemini-3.8-live")

        config = live["model"]._session_config(
            instructions="", tools=None, messages=[], settings={}, native_tools=[]
        )
        assert (
            config["delegation"]["acknowledgement_delay_ms"]
            == gpt_live.ACKNOWLEDGE_AFTER_MS
        )
        assert config["delegation"]["responses"]["model"]
        assert other["model"] == "google:gemini-3.8-live"

    @pytest.mark.asyncio
    async def test_gpt_lives_voice_hears_the_window_her_prompt_replays(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Seeded with less than the backend reads, the voice lost the
        turns between the two cuts (2026-11-22). It hears the turns her
        prompt replays, and the running summary ahead of them."""
        from app.services.ai.domains.chat.summary import INTRO

        built, realtime = await _built(
            monkeypatch,
            model="openai:gpt-live-1.1",
            instructions="Keep it short.",
            thread=[
                (MessageRole.USER, "how is the browser built?"),
                (MessageRole.ASSISTANT, "On htmx."),
                (MessageRole.USER, "and the chart?"),
            ],
            dropped=1,
            summary=f"{INTRO}\nThey asked how the browser is built.",
        )

        seeded = [message.parts[0].content for message in realtime["message_history"]]
        assert seeded == ["On htmx.", "and the chart?"]
        assert built["seeded"] == 3  # the backend's text leaves them out
        told = realtime["model_settings"]["openai_live_instructions"]
        assert f"{INTRO}\nThey asked how the browser is built." in told

    @pytest.mark.asyncio
    async def test_gpt_live_is_seeded_within_what_it_accepts(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """OpenAI refuses a seed of more than 128 items ("array too long")
        or 8,192 tokens ("Initial items must not exceed 8192 tokens"),
        measured 2026-11-22: the latest turns that fit."""
        from app.services.ai.domains.voice import realtime_calls

        many = [(MessageRole.USER, f"turn {n}") for n in range(300)]
        built, realtime = await _built(
            monkeypatch, model="openai:gpt-live-1.1", thread=many
        )
        assert len(realtime["message_history"]) == built["seeded"] == 128
        assert realtime["message_history"][-1].parts[0].content == "turn 299"

        long = [(MessageRole.USER, "x" * 1_000) for _ in range(100)]
        built, realtime = await _built(
            monkeypatch, model="openai:gpt-live-1.1", thread=long
        )
        sent = sum(len(m.parts[0].content) for m in realtime["message_history"])
        assert 0 < sent <= realtime_calls.LIVE_SEED_CHARS
        assert built["seeded"] == len(realtime["message_history"])

    @pytest.mark.asyncio
    async def test_a_seeded_reply_keeps_what_its_turn_did(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The backend read what its last turns ran from their steps in
        its history text (#243); seeded, a reply carries them too."""
        _, realtime = await _built(
            monkeypatch,
            model="openai:gpt-live-1.1",
            thread=[(MessageRole.ASSISTANT, "Filed it.")],
            steps=[{"tool": "lookup", "args": '{"q": "atm"}', "result": "5"}],
        )

        [reply] = realtime["message_history"]
        assert reply.parts[0].content.startswith("Assistant steps: lookup(")
        assert reply.parts[0].content.endswith("\nFiled it.")

    @pytest.mark.asyncio
    async def test_every_other_engine_hears_the_thread_in_its_prompt(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, realtime = await _built(
            monkeypatch, thread=[(MessageRole.USER, "how is the browser built?")]
        )
        assert realtime["message_history"] is None


# An agent's length sections, as its rows give them (``agent_loader``).
TYPED_LENGTH = "## TYPED"
CALL_LENGTH = "## CALL"


async def _built(
    monkeypatch: pytest.MonkeyPatch, held: str | None = None, **asked: Any
) -> tuple[dict[str, Any], dict[str, Any]]:
    """What ``realtime_for`` built her with (``_build_turn``'s keywords) and
    what it asked her realtime agent for, with the prompt she was built on
    (``system_prompt``), the manners closing it (``manners``), the length
    it answers at (``answer_section``) and the agent it named (``slug``); the
    agent row
    the default, or the one the conversation is ``held`` with, on Gemini
    Live unless ``model`` says."""
    from dataclasses import replace

    from app.services.ai.domains.chat import agent_loader
    from app.services.ai.domains.voice import realtime_calls
    from app.services.ai.models import Conversation
    from app.services.ai.service import chat

    # GPT-Live's model is built here (``gpt_live.for_call``), key and all.
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    config = replace(
        agent_loader.default_agent_config(),
        answer_section=TYPED_LENGTH,
        call_section=CALL_LENGTH,
    )
    conversation = Conversation(id="c", provider=AIProvider.GOOGLE, model="m")
    if held:
        conversation.metadata[chat.AGENT_KEY] = held
    built: dict[str, Any] = {}
    configs: list[Any] = []

    history = asked.pop("history", "")
    steps = asked.pop("steps", None)
    for role, text in asked.pop("thread", []):
        conversation.add_message(
            role, text, metadata={"tool_trace": steps} if steps else None
        )
    # Where her history window starts, and the summary ahead of it.
    dropped, summary = asked.pop("dropped", 0), asked.pop("summary", "")

    async def build_turn(conversation: Any, agent_config: Any, **kwargs: Any) -> Any:
        built.update(kwargs, slug=agent_config.slug)
        built["held"] = conversation.metadata.get(chat.AGENT_KEY)
        configs.append(agent_config)
        agent = SimpleNamespace(
            system_prompt_parts=_no_parts,
            realtime=lambda model, **kw: {**kw, "model": model},
        )
        return SimpleNamespace(
            conversation=conversation,
            agent=agent,
            conversation_context=history,
            history_start=dropped,
            history_summary=summary,
        )

    async def _no_parts() -> list[Any]:
        return []

    async def resolve(slug: str | None = None, **_: Any) -> Any:
        return replace(config, slug=slug) if slug else config

    monkeypatch.setattr(chat, "resolve_agent", resolve)
    realtime, slug = await realtime_calls.realtime_for(
        SimpleNamespace(_build_turn=build_turn),
        conversation=conversation,
        agent_slug=None,
        user_id=USER,
        **{"model": "google:gemini-3.8-live", "voice": _voice(), **asked},
    )
    config = configs[0]
    told = {
        "system_prompt": config.system_prompt,
        "manners": config.manners,
        "answer_section": config.answer_section,
        "slug": slug,
    }
    return built, realtime | told


class TestACallRemembers:
    """A call opens on a thread that ends with HER last reply - the one
    before it ended there - and the history builder assumed the last
    message was a question being asked now: it set it aside and returned
    nothing unless it was yours. Every call started blank ("I can't see
    our previous conversation", 2026-09-30)."""

    def test_a_call_opens_with_the_thread_so_far(self) -> None:
        from app.services.ai.models import Conversation, MessageRole
        from app.services.ai.service.prompt import PromptMixin

        conversation = Conversation(
            id="c1", provider=AIProvider.GOOGLE, model="gemini-3.8-live"
        )
        conversation.add_message(MessageRole.USER, "You should see a $1,500 charge.")
        conversation.add_message(
            MessageRole.ASSISTANT, "Blondin Endodontics, $1,500, on your AMEX."
        )

        history = PromptMixin._build_conversation_context(  # type: ignore[arg-type]
            None, conversation
        )

        assert "User: You should see a $1,500 charge." in history
        assert history.rstrip().endswith(
            "Assistant: Blondin Endodontics, $1,500, on your AMEX."
        )

    def test_a_typed_turn_still_ends_on_the_question(self) -> None:
        from app.services.ai.models import Conversation, MessageRole
        from app.services.ai.service.prompt import PromptMixin

        conversation = Conversation(id="c2", provider=AIProvider.OPENAI, model="m")
        conversation.add_message(MessageRole.USER, "Hi")
        conversation.add_message(MessageRole.ASSISTANT, "Hello")
        conversation.add_message(MessageRole.USER, "And now?")

        history = PromptMixin._build_conversation_context(  # type: ignore[arg-type]
            None, conversation
        )

        assert history.endswith("\n\nUser: And now?")
        assert history.count("And now?") == 1


# Saves a turn, then reads the conversation back to check it: two reads
# by construction, not a loop.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestACutCall:
    """A call can drop mid-answer (a restart, the network, a hang-up). What
    was said and run so far is kept, marked, and a call soon after picks
    up where it stopped."""

    @pytest.mark.asyncio
    async def test_a_turn_cut_off_is_kept_and_marked(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        realtime = FakeRealtime(_turn()[:2])  # you asked; she started working

        async def hang_up(session: object) -> None:
            await asyncio.sleep(0.05)
            await _hang_up(session)

        await _call(
            async_db_session,
            realtime,
            conversation.id,
            "google:gemini-3.8-live",
            alongside=hang_up,
        )

        stored = await ai_service.get_conversation(conversation.id)
        user, reply = stored.messages[-2:]
        assert user.content == "How much is left?"
        assert reply.metadata["interrupted"] is True
        assert [step["tool"] for step in reply.metadata["tool_trace"]] == ["run_code"]

    @pytest.mark.asyncio
    async def test_work_the_session_lost_is_logged(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Asked to put a list on a table, GPT-Live said it would and the
        call went quiet: whether its backend failed was nowhere, the
        session's own errors were dropped (2026-11-22)."""
        from pydantic_ai.messages import RealtimeSessionErrorEvent

        from app.services.ai.domains.voice import realtime_calls
        from tests._realtime import FakeRealtime

        told: list[tuple[Any, ...]] = []
        monkeypatch.setattr(
            realtime_calls.logger, "warning", lambda *a, **kw: told.append((a, kw))
        )
        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        lost = RealtimeSessionErrorEvent(
            message="The delegated backend did not finish (incomplete).",
            code="response_incomplete",
        )

        await _call(
            async_db_session,
            FakeRealtime([lost]),
            conversation.id,
            "openai:gpt-live-1.1",
        )

        [(_, fields)] = told
        assert fields["error"] == lost.message
        assert fields["code"] == "response_incomplete"

    @pytest.mark.asyncio
    async def test_a_local_models_turn_is_saved_under_its_whole_id(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A local model's id has a colon of its own ("qwen3.8:27b"): only
        the first one ends the provider's prefix."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()

        await _call(
            async_db_session,
            FakeRealtime(_turn()[:2]),
            conversation.id,
            "llamacpp:qwen3.8:27b",
        )

        reply = (await ai_service.get_conversation(conversation.id)).messages[-1]
        assert (reply.metadata["provider"], reply.metadata["model"]) == (
            "llamacpp",
            "qwen3.8:27b",
        )

    @pytest.mark.asyncio
    async def test_a_call_soon_after_picks_up_the_question(self) -> None:
        from datetime import UTC, datetime

        conversation = await _conversation()
        await save_turn(
            ai_service,
            conversation.id,
            "How much is left?",
            "",
            [],
            model="gemini-3.8-live",
            provider="google",
            interrupted=True,
        )
        stored = await ai_service.get_conversation(conversation.id)
        at = stored.messages[-1].timestamp
        at = at if at.tzinfo else at.replace(tzinfo=UTC)

        assert resumed(stored, now=at) == "How much is left?"
        # after the window it is a new call, not a dropped one
        assert resumed(stored, now=at + RESUME_WINDOW * 2) is None
        assert resumed(stored, now=datetime.now(UTC) + RESUME_WINDOW * 2) is None

    @pytest.mark.asyncio
    async def test_a_reply_names_the_agent_that_answered(self) -> None:
        """A call answered by a voice agent opened the chat agent's editor
        from its reply: the reply keeps who answered, as a typed one does."""
        conversation = await _conversation()
        await save_turn(
            ai_service,
            conversation.id,
            "How much is left?",
            "Forty dollars.",
            [],
            model="gemini-3.8-live",
            provider="google",
            agent="assistant-voice",
        )
        stored = await ai_service.get_conversation(conversation.id)
        assert stored.messages[-1].metadata["agent"] == {"slug": "assistant-voice"}

    @pytest.mark.asyncio
    async def test_a_finished_turn_is_not_picked_up(self) -> None:
        conversation = await _conversation()
        await save_turn(
            ai_service,
            conversation.id,
            "How much is left?",
            "You're $199.39 over.",
            [],
            model="gemini-3.8-live",
            provider="google",
        )
        stored = await ai_service.get_conversation(conversation.id)
        assert resumed(stored) is None


class TestTheLedger:
    """A call's row is opened with it and billed as it runs: a call cut off
    by a killed process still has what it cost to its last turn."""

    @pytest.mark.asyncio
    async def test_the_call_is_priced_from_its_usage(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """At the catalog's rates: text, audio and cached input each at its
        own, then text and audio output (Pydantic AI's totals include the
        audio and the cached share)."""
        await _priced(async_db_session, monkeypatch)
        usage = SimpleNamespace(
            input_tokens=15_299,
            input_audio_tokens=1_000,
            cache_read_tokens=12_000,
            cache_audio_read_tokens=0,
            output_tokens=887,
            output_audio_tokens=600,
            tool_calls=2,
        )

        row_id = await calls.open_realtime(
            async_db_session, "gpt-realtime-2.1", conversation_id="c-1"
        )
        cost = await calls.bill_realtime(
            async_db_session,
            row_id,
            usage,
            seconds=49.9,
            rates=await calls.realtime_price("gpt-realtime-2.1"),
        )

        row = await _the_row(async_db_session)
        assert (row.action, row.model_id, row.conversation_id) == (
            "realtime",
            "gpt-realtime-2.1",
            "c-1",
        )
        text_in, audio_in, cached = 2_299 * 4e-6, 1_000 * 32e-6, 12_000 * 0.4e-6
        text_out, audio_out = 287 * 24e-6, 600 * 64e-6
        assert row.total_cost == pytest.approx(
            text_in + audio_in + cached + text_out + audio_out
        )
        assert cost == pytest.approx(row.total_cost)
        assert (row.input_tokens, row.output_tokens, row.tool_calls) == (15_299, 887, 2)
        assert row.audio_seconds == pytest.approx(49.9)

    @pytest.mark.asyncio
    async def test_an_engine_priced_by_the_minute_is_billed_by_the_second(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GPT-Live lists a per-minute rate and no token price: its voice
        costs its length."""
        await _priced(async_db_session, monkeypatch)
        rates = await calls.realtime_price("gpt-live-1")
        assert calls.per_second(rates) == pytest.approx(0.05 / 60)
        by_tokens = await calls.realtime_price("gpt-realtime-2.1")
        assert calls.per_second(by_tokens) is None
        usage = SimpleNamespace(input_tokens=9_000, output_tokens=700)

        db = async_db_session
        row_id = await calls.open_realtime(db, "gpt-live-1", conversation_id="c")
        await calls.bill_realtime(db, row_id, usage, seconds=90, rates=rates)
        await calls.bill_realtime(db, row_id, usage, seconds=120, rates=rates)

        row = await _the_row(async_db_session)
        assert row.total_cost == pytest.approx(0.10)  # two minutes at $0.05
        assert row.audio_seconds == pytest.approx(120)

    @pytest.mark.asyncio
    async def test_the_work_it_hands_off_is_billed_by_its_tokens(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """GPT-Live's per-minute rate is its voice; the model it hands its
        work to bills its tokens as any model does: one call's 496,505
        went unpriced (2026-11-22)."""
        await _priced(async_db_session, monkeypatch)
        usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=100_000)

        db = async_db_session
        row_id = await calls.open_realtime(db, "gpt-live-1", conversation_id="c")
        cost = await calls.bill_realtime(
            db,
            row_id,
            usage,
            seconds=60,
            rates=await calls.realtime_price("gpt-live-1"),
            delegated=await calls.realtime_price("gpt-4o-mini"),
        )

        assert cost == pytest.approx(0.05 + 0.15 + 0.06)  # a minute, then tokens
        row = await _the_row(async_db_session)
        assert row.total_cost == pytest.approx(cost)

    @pytest.mark.asyncio
    async def test_a_calls_turn_counts_the_model_it_handed_work_to(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Read off the session (``delegated_model``, as Pydantic AI
        records it): the call never names its backend itself."""
        from pydantic_ai.messages import ModelResponse

        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        realtime = FakeRealtime(_turn())
        handed = {"delegated_model": "gpt-4o-mini"}
        realtime.live.messages = [ModelResponse(parts=[], provider_details=handed)]

        await _call(
            async_db_session,
            realtime,
            conversation.id,
            "openai:gpt-live-1",
        )

        row = await _the_row(async_db_session)
        voice = (row.audio_seconds or 0) * 0.05 / 60
        tokens = 100 * 0.15e-6 + 40 * 0.60e-6  # the fake session's usage
        assert row.total_cost - voice == pytest.approx(tokens)

    @pytest.mark.asyncio
    async def test_a_call_with_no_usage_has_its_row_written_before_it_returns(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The row is opened beside the call; a call that ends with no usage
        to bill still waits for it, so no write outlives the call (one that
        did committed on a later test's database)."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        realtime = FakeRealtime(_turn())
        realtime.live.usage = None
        opened = calls.open_realtime

        async def slow_open(*args: Any, **kwargs: Any) -> int | None:
            await asyncio.sleep(0.05)
            return await opened(*args, **kwargs)

        monkeypatch.setattr(calls, "open_realtime", slow_open)

        await _call(
            async_db_session,
            realtime,
            conversation.id,
            "openai:gpt-live-1",
        )

        await _the_row(async_db_session)


class TestTheSettings:
    """Each provider's session settings, from one place."""

    def test_openai_speaks_her_voice_and_transcribes_what_you_said(self) -> None:
        from app.services.ai.domains.voice.catalog import OPENAI_STEERS
        from app.services.ai.domains.voice.session_settings import (
            INPUT_TRANSCRIPTION,
            session_settings,
        )

        voice = _voice("cedar", speed=1.2)
        assert session_settings(
            "openai:gpt-realtime-2.1", voice, 1200, steering=OPENAI_STEERS
        ) == {
            "openai_voice": "cedar",
            "input_transcription_model": INPUT_TRANSCRIPTION,
            "openai_output_speed": 1.2,
            "openai_input_noise_reduction": "far_field",
            "openai_turn_detection": {"type": "semantic_vad", "eagerness": "low"},
            "max_tokens": 1200,
        }

    def test_openai_speaks_no_faster_than_it_can(self) -> None:
        """OpenAI's realtime models take 0.25-1.5; the voice's own range is
        wider."""
        from app.services.ai.domains.voice.catalog import OPENAI_STEERS
        from app.services.ai.domains.voice.session_settings import session_settings

        found = session_settings(
            "openai:gpt-realtime-2.1", _voice(speed=2.0), None, steering=OPENAI_STEERS
        )
        assert found["openai_output_speed"] == 1.5

    def test_an_engine_whose_row_takes_no_speed_is_sent_none(self) -> None:
        """The voice's speed goes where the engine's row says it steers one."""
        from app.services.ai.domains.voice.session_settings import session_settings

        found = session_settings(
            "openai:gpt-realtime-2.1", _voice(speed=1.2), None, steering=["tone"]
        )
        assert "openai_output_speed" not in found

    def test_openai_takes_no_turn_for_a_noise(self) -> None:
        """A laptop's keys and room set off OpenAI's default detector: it
        answered noise with "what's next?" and cut in on a pause mid-thought.
        Noise filtered for a laptop mic; a turn ends when the thought does."""
        from app.services.ai.domains.voice.session_settings import session_settings

        found = session_settings("openai:gpt-realtime-2.1", _voice(), None)
        assert found["openai_input_noise_reduction"] == "far_field"
        assert found["openai_turn_detection"]["type"] == "semantic_vad"

    def test_gemini_keeps_its_own_voice_and_transcription(self) -> None:
        """Gemini transcribes by default and has no OpenAI voices; sending
        OpenAI's settings would name a voice it does not have."""
        from app.services.ai.domains.voice.session_settings import session_settings

        voice = _voice("cedar")
        assert session_settings("google:gemini-3.8-live", voice, 1200) == {
            "max_tokens": 1200,
            "google_vad": {
                "start_sensitivity": "low",
                "end_sensitivity": "high",
                "silence_duration_ms": 800,
            },
        }

    def test_a_call_speaks_her_voice_on_its_vendor_only(self) -> None:
        """One voice: a call on her engine's vendor speaks it; another
        vendor's speaks its own (her there is another profile)."""
        from app.services.ai.domains.voice.session_settings import session_settings

        voice = _voice("Kore", "gemini")
        assert (
            session_settings("google:gemini-3.8-live", voice, None)["google_voice"]
            == "Kore"
        )
        for other in ("openai:gpt-realtime-2.1", "openai:gpt-live-1"):
            assert "openai_voice" not in session_settings(other, voice, None)

    @pytest.mark.parametrize(
        ("accent", "locale"),
        [("british", "en-GB"), ("australian", "en-AU"), ("none", None)],
    )
    def test_gemini_live_speaks_in_her_accents_locale(
        self, accent: str, locale: str | None
    ) -> None:
        """Gemini Live conditions its voice on en-US unless told a locale,
        over the accent her instructions ask for; none picked, none set."""
        from app.services.ai.domains.voice.live_engines import GEMINI_LIVE
        from app.services.ai.domains.voice.session_settings import session_settings

        voice = _voice("Kore", "gemini")
        voice.TTS_DELIVERY = {"accent": accent}
        found = session_settings(
            "google:gemini-3.8-live", voice, None, steering=GEMINI_LIVE
        )

        assert found.get("google_language_code") == locale

    def test_an_engine_that_takes_no_locale_is_sent_none(self) -> None:
        """Only an engine whose row says it takes one ("locale" in its
        steers): an older Gemini Live picks its language itself."""
        from app.services.ai.domains.voice.session_settings import session_settings

        voice = _voice("Kore", "gemini")
        voice.TTS_DELIVERY = {"accent": "british"}
        found = session_settings("google:gemini-2.5-live", voice, None, steering=[])

        assert "google_language_code" not in found

    async def test_a_locale_edited_on_its_row_is_the_one_set(
        self, async_db_session: AsyncSession
    ) -> None:
        from sqlmodel import col, update

        from app.core.config import settings
        from app.services.ai.domains.voice import profiles
        from app.services.ai.domains.voice.session_settings import session_settings
        from app.services.ai.models.voice import VoiceAccent

        await async_db_session.exec(
            update(VoiceAccent)
            .where(col(VoiceAccent.key) == "british")
            .values(locale="en-IE")
        )
        await profiles.active_settings(async_db_session, settings)
        voice = _voice("Kore", "gemini")
        voice.TTS_DELIVERY = {"accent": "british"}

        found = session_settings(
            "google:gemini-3.8-live", voice, None, steering=["locale"]
        )
        assert found["google_language_code"] == "en-IE"

    def test_gemini_waits_out_a_breath_mid_thought(self) -> None:
        """Quick to end a turn, but not on a pause mid-sentence: Google's
        advice against cutting in is 500-800ms of silence."""
        from app.services.ai.domains.voice.session_settings import session_settings

        vad = session_settings("google:gemini-3.8-live", _voice(), None)["google_vad"]
        assert vad["silence_duration_ms"] == 800

    def test_gpt_live_through_pydantic_ai_is_told_how_to_speak(self) -> None:
        """#274's trial: GPT-Live run by Pydantic AI. Its voice model takes
        the call manners as its own instructions (her agent's prompt goes
        to the backend that does the work); it has no token limit, no
        speed and no Realtime transcription setting."""
        from app.services.ai.domains.voice.session_settings import session_settings

        assert session_settings(
            "openai:gpt-live-1",
            _voice("cedar", speed=1.2),
            1200,
            instructions="Keep it short.",
        ) == {"openai_voice": "cedar", "openai_live_instructions": "Keep it short."}

    def test_gemini_does_not_take_the_tv_for_you(self) -> None:
        """A TV in the room held Gemini's turn open: it heard "speech",
        never decided you had finished, and never answered - you could not
        be heard until you hung up and called back (2026-09-30). Stricter
        about what starts a turn, quicker to end one."""
        from app.services.ai.domains.voice.session_settings import session_settings

        vad = session_settings("google:gemini-3.8-live", _voice(), None)["google_vad"]
        assert (vad["start_sensitivity"], vad["end_sensitivity"]) == ("low", "high")


# Saves a turn, then reads the conversation back to check it: two reads
# by construction, not a loop.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestDrivingACall:
    """``drive`` runs a call to its end, whichever way its audio travels."""

    @pytest.mark.asyncio
    async def test_it_saves_each_turn_tells_the_page_and_prices_the_call(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        realtime = FakeRealtime(_turn())
        seen: list[object] = []
        saved: list[bool] = []
        beside: list[object] = []

        async def alongside(session: object) -> None:
            beside.append(session)
            await asyncio.sleep(0)
            await _hang_up(session)

        async def on_event(event: object) -> None:
            seen.append(event)

        async def on_saved(cost: float) -> None:
            saved.append(cost)

        await _call(
            async_db_session,
            realtime,
            conversation.id,
            "google:gemini-3.8-live",
            alongside=alongside,
            on_event=on_event,
            on_saved=on_saved,
        )

        assert realtime.provider_session is None  # the relay's own session
        assert beside == [realtime.live]
        assert len(seen) == len(_turn()) and len(saved) == 1
        assert saved[0] > 0  # the call's running cost, for the call bar
        stored = await ai_service.get_conversation(conversation.id)
        reply = stored.messages[-1]
        assert reply.content == "You're $199.39 over."
        assert (reply.metadata["provider"], reply.metadata["model"]) == (
            "google",
            "gemini-3.8-live",
        )
        # the turn's own share of the call, for its footer, like a typed turn
        assert (reply.metadata["input_tokens"], reply.metadata["output_tokens"]) == (
            100,
            40,
        )
        assert reply.metadata["cost"] == pytest.approx(saved[0])
        row = await _the_row(async_db_session)
        assert (row.action, row.model_id) == ("realtime", "gemini-3.8-live")
        assert row.total_cost > 0  # priced at the catalog's Gemini rates

    @pytest.mark.asyncio
    async def test_a_turn_keeps_how_long_the_caller_waited(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its first word's wait, on the reply, for the voice dialog's
        "to first word"."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        audio = SpeechPartDelta(speaker="assistant", audio_chunk=b"hi")
        events = [
            RealtimeInputSpeechEndEvent(item_id="a"),
            PartDeltaEvent(index=1, delta=audio),
            *_turn(),
        ]

        await _call(
            async_db_session,
            FakeRealtime(events),
            conversation.id,
            "google:gemini-3.8-live",
        )

        reply = (await ai_service.get_conversation(conversation.id)).messages[-1]
        assert reply.metadata["first_word_ms"] >= 0
        assert reply.metadata["response_time_ms"] >= reply.metadata["first_word_ms"]

    @pytest.mark.asyncio
    async def test_a_turn_it_hands_off_names_its_row(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A turn run beside the call (a picture looked at) names the call's
        ledger row, written as the audio starts rather than ahead of it."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        named: list[int | None] = []

        async def alongside(session: object) -> None:
            named.append(await calls.handed_off_call())
            await _hang_up(session)

        await _call(
            async_db_session,
            FakeRealtime(_turn()),
            conversation.id,
            "google:gemini-3.8-live",
            alongside=alongside,
        )

        row = await _the_row(async_db_session)
        assert named == [row.id]
        assert await calls.handed_off_call() is None  # the call's only

    @pytest.mark.asyncio
    async def test_the_row_is_billed_as_each_turn_is_saved(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The call's row is in the ledger while it runs, at what it has
        cost so far: by the second on an engine priced by time."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation(AIProvider.OPENAI, "gpt-live-1")
        ticks = iter([60.0, 90.0])  # the turn saved, then hung up
        monkeypatch.setattr(
            "app.services.ai.domains.voice.realtime_calls._elapsed",
            lambda started: next(ticks),
        )
        during: list[tuple[float, float]] = []

        async def on_saved(cost: float) -> None:
            row = await _the_row(async_db_session)
            during.append((cost, row.total_cost))

        await _call(
            async_db_session,
            FakeRealtime(_turn()),
            conversation.id,
            "openai:gpt-live-1",
            on_saved=on_saved,
        )

        assert during == [(pytest.approx(0.05), pytest.approx(0.05))]
        row = await _the_row(async_db_session)
        assert row.total_cost == pytest.approx(0.075)  # 90 seconds
        assert row.conversation_id == conversation.id

    @pytest.mark.asyncio
    async def test_a_card_shows_as_she_draws_it(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A chart is up while she talks about it, not once the turn is
        saved: each card drawn is told the moment its step finishes."""
        from app.services.ai.domains.chat import cards
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        order: list[object] = []
        heard: list[bool] = []

        async def on_event(event: object) -> None:
            if isinstance(event, FunctionToolCallEvent):  # her script draws
                staged = cards._staged.get()
                assert staged is not None
                staged.append({"kind": cards.MARKER, "id": "c1"})
                heard.append(cards._heard.get())

        async def on_drawn(ids: list[str]) -> None:
            order.append(ids)

        async def on_saved(cost: float) -> None:
            order.append("saved")

        await _call(
            async_db_session,
            FakeRealtime(_turn()),
            conversation.id,
            "google:gemini-3.8-live",
            on_event=on_event,
            on_drawn=on_drawn,
            on_saved=on_saved,
        )

        assert order == [["c1"], "saved"]
        assert heard == [True]  # the card answers what to say beside it
        stored = await ai_service.get_conversation(conversation.id)
        trace = stored.messages[-1].metadata["tool_trace"]
        assert trace[-1]["component"] == [{"kind": cards.MARKER, "id": "c1"}]

    @pytest.mark.asyncio
    async def test_a_call_that_shows_no_cards_has_none_to_talk_beside(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A meeting's voice is heard by a room shown no card: a card drawn
        there does not answer "they are looking at it" (``cards.SAY``)."""
        from app.services.ai.domains.chat import cards
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        heard: list[bool] = []

        async def on_event(event: object) -> None:
            heard.append(cards._heard.get())

        await _call(
            async_db_session,
            FakeRealtime(_turn()),
            conversation.id,
            "google:gemini-3.8-live",
            on_event=on_event,
        )

        assert heard and not any(heard)

    @pytest.mark.asyncio
    async def test_a_card_stays_with_its_turn_after_a_silent_one(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A turn that ended with nothing said lost track of the cards:
        the next one drawn showed under the turn after it."""
        from app.services.ai.domains.chat import cards
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()
        shown: list[list[str]] = []

        async def on_event(event: object) -> None:
            if isinstance(event, FunctionToolCallEvent):
                staged = cards._staged.get()
                assert staged is not None
                staged.append({"kind": cards.MARKER, "id": "c1"})

        async def on_drawn(ids: list[str]) -> None:
            shown.append(ids)

        await _call(
            async_db_session,
            FakeRealtime([RealtimeTurnCompleteEvent(), *_turn()]),
            conversation.id,
            "google:gemini-3.8-live",
            on_event=on_event,
            on_drawn=on_drawn,
        )

        assert shown == [["c1"]]
        stored = await ai_service.get_conversation(conversation.id)
        trace = stored.messages[-1].metadata["tool_trace"]
        assert trace[-1]["component"] == [{"kind": cards.MARKER, "id": "c1"}]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("ends", [False, True])
    async def test_a_call_says_who_ended_it(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        ends: bool,
    ) -> None:
        """The person hanging up and the provider ending the session look
        the same on the page (the call drops): ``drive`` says which, so a
        dropped call is in the log, not a mystery."""
        from tests._realtime import FakeRealtime

        await _priced(async_db_session, monkeypatch)
        conversation = await _conversation()

        async def alongside(session: object) -> None:
            if ends:  # the person stays on; the provider ends it
                await asyncio.Event().wait()
            await asyncio.sleep(0)
            await _hang_up(session)

        ended = await _call(
            async_db_session,
            FakeRealtime(_turn(), ends=ends),
            conversation.id,
            "google:gemini-3.8-live",
            alongside=alongside,
        )

        assert ended == ("provider" if ends else "page")


def test_a_call_speaks_only_a_prebuilt_gemini_voice(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Gemini Live has the 30 prebuilt voices, not its library's."""
    from app.services.ai.domains.voice import library
    from app.services.ai.domains.voice.models import VoiceInfo

    amelia = VoiceInfo(
        id="voice_en_gb_amelia",
        name="Amelia",
        provider_id="gemini",
        model_ids=["gemini-3.8-flash-tts"],
        description="Bright, clear",
        gender="female",
        accent="British",
    )
    monkeypatch.setattr(library, "KEPT", {amelia.id: amelia})

    assert call_voice("google:gemini-3.8-live", "gemini", "Kore") == "Kore"
    assert call_voice("google:gemini-3.8-live", "gemini", "voice_en_gb_amelia") is None
