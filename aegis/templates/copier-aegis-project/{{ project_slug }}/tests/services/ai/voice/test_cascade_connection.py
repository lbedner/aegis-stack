"""A cascade call through a real Pydantic AI session: a spoken turn is
heard, answered by a chat model (a tool call on the way), and said back a
sentence at a time, and the session closes the turn as it does on Gemini
Live. The ear, the transcriber, the voice and the chat model are stood in
for (``turns`` has its own tests)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import contextlib
from types import SimpleNamespace
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.messages import (
    BinaryContent,
    FunctionToolResultEvent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartDeltaEvent,
    PartEndEvent,
    RealtimeResponseInterruptedEvent,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    SpeechPartDelta,
    SystemPromptPart,
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaThinkingPart,
    DeltaToolCall,
    FunctionModel,
)
import pytest

from app.core import speech_server, steps
from app.core.speech_server import SpeechServerError
from app.services.ai.domains.voice.call_turns import as_heard
from app.services.ai.domains.voice.cascade import call, connection, voice
from app.services.ai.domains.voice.cascade.call import CascadeRealtimeModel, for_call
from app.services.ai.domains.voice.models import AudioFormat
from app.services.ai.domains.voice.tts import realtime
from tests._cascade import ask, chain, ear, hear, said, say
from tests._realtime import until

ANSWER = "Your checking has 42 dollars. Nothing else moved."


async def _brain(
    messages: list[ModelMessage], info: AgentInfo, aside: str = ""
) -> AsyncIterator[Any]:
    """Looks the balance up first (writing ``aside`` beside the call), then
    answers in two sentences."""
    returned = any(
        isinstance(part, ToolReturnPart)
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
    )
    if not returned:
        if aside:
            yield aside
        yield {0: DeltaToolCall("balance", "{}", tool_call_id="call-1")}
        return
    for piece in ("Your checking has 42 ", "dollars. Nothing ", "else moved."):
        yield piece


def _agent(**given: Any) -> Agent:
    """One who can look the balance up, as ``_brain`` does."""
    agent = Agent(**given)

    @agent.tool_plain
    def balance() -> str:
        """The checking balance."""
        return "$42"

    return agent


async def _to_the_end(session: Any, within: float = 5) -> list[Any]:
    """The session's events, to the end of the turn."""
    events: list[Any] = []
    async with asyncio.timeout(within):
        async for event in session:
            events.append(event)
            if isinstance(event, RealtimeTurnCompleteEvent):
                break
    return events


def _spoken(events: list[Any]) -> list[SpeechPartDelta]:
    """What is said in ``events``, piece by piece."""
    return [
        event.delta
        for event in events
        if isinstance(event, PartDeltaEvent)
        and isinstance(event.delta, SpeechPartDelta)
    ]


def _voiced(events: list[Any]) -> list[bytes]:
    return [delta.audio_chunk for delta in _spoken(events) if delta.audio_chunk]


def _parts(session: Any, kind: type[Any]) -> list[Any]:
    """The parts of a ``kind`` in the session's history."""
    return [
        part
        for message in session.all_messages()
        for part in message.parts
        if isinstance(part, kind)
    ]


async def test_a_spoken_turn_is_answered_and_said_back() -> None:
    realtime = _agent().realtime(chain(_brain), instructions="Be brief.")
    async with realtime.session() as session:
        assert session.audio_input_sample_rate == 16_000
        await ask(session)
        events = await _to_the_end(session)

    assert [part.content for part in _parts(session, ToolReturnPart)] == ["$42"]
    assert _voiced(events) == [b"Your checking has 42 dollars.", b"Nothing else moved."]
    assert [part.transcript for part in _parts(session, SpeechPart)] == [
        "What is in checking?",
        ANSWER,
    ]


async def test_each_sentences_words_come_before_its_voice() -> None:
    """The page lights the part she names once the voice queued ahead has
    played: her words sent after their own sentence's voice counted it as
    ahead, so a part lit as she finished saying it, not as she began."""
    realtime = _agent().realtime(chain(_brain), instructions="Be brief.")
    async with realtime.session() as session:
        await ask(session)
        events = await _to_the_end(session)

    order = [
        kind
        for delta in _spoken(events)
        if delta.speaker == "assistant"
        for kind, given in (
            ("words", delta.transcript_delta),
            ("voice", delta.audio_chunk),
        )
        if given
    ]
    assert order == ["words", "voice", "words", "voice"]


async def test_speaking_over_the_answer_cuts_it_off() -> None:
    """The caller talks while the answer is being said: what was not said
    yet is dropped, and the session hears the reply was interrupted."""
    hold = asyncio.Event()

    async def slow(sentence: str) -> AsyncIterator[bytes]:
        if sentence != "Your checking has 42 dollars.":
            await hold.wait()
        yield sentence.encode()

    async def answers(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        for piece in ("Your checking has 42 dollars. ", "Nothing else moved."):
            yield piece

    kinds: list[str] = []
    async with Agent().realtime(chain(answers, slow)).session() as session:
        await ask(session)
        async for event in session:
            kinds.append(type(event).__name__)
            if isinstance(event, PartDeltaEvent) and isinstance(
                event.delta, SpeechPartDelta
            ):
                await session.send(BinaryContent(said(), media_type="audio/pcm"))
            if isinstance(event, RealtimeResponseInterruptedEvent):
                break

    assert "RealtimeResponseInterruptedEvent" in kinds
    assert not hold.is_set()


async def test_a_turn_is_one_user_part_holding_its_words() -> None:
    """Speech start, its end and its transcript are one item: no empty
    part for the speech before the words arrive."""
    ended: list[str | None] = []
    async with Agent().realtime(chain(_brain)).session() as session:
        await ask(session)
        async for event in session:
            if isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
                if event.part.speaker == "user":
                    ended.append(event.part.transcript)
                else:
                    break

    assert ended == ["What is in checking?"]


async def test_it_hears_and_speaks_in_the_voices_own_stt_and_tts() -> None:
    """The profile's STT hears a turn as a 16 kHz WAV and its TTS is asked
    for WAV, resampled to the call's 24 kHz; both bill the caller."""
    asked: list[tuple[str, Any]] = []

    async def transcribe(audio: Any, user_id: str | None = None) -> Any:
        asked.append(("heard", (audio.format, audio.sample_rate, user_id)))
        return SimpleNamespace(text="Hi")

    async def synthesize(line: Any, user_id: str | None = None) -> AsyncIterator[bytes]:
        asked.append(("said", (line.format, user_id)))
        yield realtime.wav(bytes(2 * 12_000), 12_000)

    ai = SimpleNamespace(
        stt=SimpleNamespace(transcribe=transcribe),
        tts=SimpleNamespace(synthesize_stream=synthesize),
    )
    model = await call.for_call(ai, "ollama:qwen3.8:27b", user_id="u1")

    assert model.model_name == "qwen3.8:27b"
    assert await model._hear(bytes(320)) == "Hi"
    said = b"".join([piece async for piece in model._say("Hello.")])
    assert len(said) == 2 * 24_000  # a second, at the call's rate
    assert asked == [
        ("heard", (AudioFormat.WAV, 16_000, "u1")),
        ("said", (AudioFormat.WAV, "u1")),
    ]


async def test_a_failed_hearing_is_told_once_and_the_call_goes_on() -> None:
    """The hearing server failed each turn (speaches could not load its
    model, 2026-12-12): the call ended on the first. Now the caller is told
    which server cannot hear them, once however many turns it fails, and
    the call stays on."""

    async def deaf(pcm: bytes) -> str:
        raise RuntimeError("the hearing server (parakeet) did not answer")

    model = CascadeRealtimeModel(
        FunctionModel(stream_function=_brain),
        hear=deaf,
        say=say,
        ear=ear,
        deaf="speaches stopped: your words cannot be heard",
    )
    told: list[str] = []
    with voice.notices.watching(told.append):
        async with Agent().realtime(model).session() as session:
            await ask(session)
            await ask(session)
            with contextlib.suppress(TimeoutError):  # still on, not ended
                async with asyncio.timeout(1):
                    async for _ in session:
                        pass

    assert told == ["speaches stopped: your words cannot be heard"]


async def test_a_failure_that_says_why_is_told_in_its_own_words() -> None:
    """The hearing server was fetching its model (2026-12-16) and the caller
    was told it had stopped: the server's own reason is the one to give."""
    why = "speaches is downloading its model: nothing is heard until it has"

    async def fails() -> None:
        raise SpeechServerError(why)

    told: list[str] = []
    with voice.notices.watching(told.append):
        await voice.Outage("It stopped", "Could not be heard").guard(fails())

    assert told == [why]


async def test_a_voice_that_stops_is_told_once_and_the_call_goes_on() -> None:
    """Her engine went down mid-answer (mlx-audio quit): the caller is told
    which voice cannot speak, once, and her words still reach the
    transcript; the call is not ended, nor said in another voice."""
    lines = iter((b"Your checking has 42 dollars.",))

    async def stops(sentence: str) -> AsyncIterator[bytes]:
        if (line := next(lines, None)) is None:
            raise ConnectionError("mlx-audio refused the connection")
        yield line

    model = CascadeRealtimeModel(
        FunctionModel(stream_function=_brain),
        hear=hear,
        say=stops,
        ear=ear,
        down="mlx-audio stopped: Illiana Qwen cannot speak",
    )
    told: list[str] = []
    with voice.notices.watching(told.append):
        async with _agent().realtime(model).session() as session:
            await ask(session)
            await _to_the_end(session)

    assert told == ["mlx-audio stopped: Illiana Qwen cannot speak"]
    assert _parts(session, SpeechPart)[-1].transcript == ANSWER


async def test_a_call_names_the_engine_and_the_voice_it_speaks_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.config import settings

    monkeypatch.setattr(settings, "TTS_PROVIDER", "mlx_audio")
    monkeypatch.setattr(settings, "VOICE_PROFILE", "Illiana Qwen")
    monkeypatch.setattr(settings, "STT_PROVIDER", "hearing_server")
    ai = SimpleNamespace(stt=SimpleNamespace(), tts=SimpleNamespace())

    model = await call.for_call(ai, "ollama:qwen3.8:27b", user_id="u1")

    assert model.down == "mlx-audio stopped: Illiana Qwen cannot speak"
    assert model.deaf == "Hearing server stopped: your words cannot be heard"


async def test_a_failed_answer_ends_the_call_with_its_error() -> None:
    """The local model refused the opening (past its window, a 500)."""

    async def refused(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        raise RuntimeError("context window exceeded")
        yield ""

    async with Agent().realtime(chain(refused)).session() as session:
        await session.send("Greet them.")
        with pytest.raises(RuntimeError, match="context window"):
            async with asyncio.timeout(5):
                async for _ in session:
                    pass


async def test_the_model_says_the_opening_its_cue_asks_for() -> None:
    """The call opens on the model's answer to its cue (``chat_live_lines``:
    a greeting, or picking up where the conversation was), as a realtime
    engine's does; that read of her prompt is what warms the cache."""
    asked: list[list[str]] = []
    model = chain(_asking(asked, answer="Welcome back. Still on the budget?"))
    async with Agent().realtime(model).session() as session:
        await session.send("Pick up where you were.")
        events = await _to_the_end(session)

    assert asked == [["Pick up where you were."]]
    assert _voiced(events) == [b"Welcome back.", b"Still on the budget?"]


async def _staged(model: CascadeRealtimeModel) -> list[Any]:
    """The stages one spoken turn goes through, as a watcher is told them
    (``connection.stages``), to the end of its answer."""
    told: list[Any] = []
    with connection.stages.watching(told.append):
        async with _agent().realtime(model).session() as session:
            await ask(session)
            await _to_the_end(session)
    return told


async def test_each_stage_of_a_turn_is_told_as_it_starts() -> None:
    """A call on a local model sat on "working" for minutes with nothing to
    say which part was slow: the model was reading a 20k-token prompt
    (2026-11-21). Hearing, then the model reading the call, once per
    request (again after the tool's result)."""
    told = await _staged(chain(_brain))

    assert told == [connection.HEARING, connection.READING, connection.READING]


async def test_the_model_thinking_is_a_stage_of_its_own() -> None:
    """A local model thinks before it answers: the call says so, not that
    it is still reading."""

    async def thinking(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        yield {0: DeltaThinkingPart(content="They want the balance.")}
        yield "You have 42 dollars."

    told = await _staged(chain(thinking))

    assert told == [connection.HEARING, connection.READING, steps.THINKING]


async def test_a_turn_with_no_words_ends_its_steps() -> None:
    """Heard as nothing (a cough): no answer comes, so the steps end."""

    async def nothing(pcm: bytes) -> str:
        return ""

    model = chain(_brain, hear=nothing)
    told: list[Any] = []
    with connection.stages.watching(told.append):
        async with Agent().realtime(model).session() as session:
            await ask(session)
            async with asyncio.timeout(5):
                while None not in told:
                    await asyncio.sleep(0.01)

    assert told == [connection.HEARING, None]


async def test_a_question_asked_during_the_openings_read_says_it_waits() -> None:
    """The question waits behind the opening's read of the prompt (Ollama
    runs one request at a time)."""
    gate = asyncio.Event()
    told: list[Any] = []
    with connection.stages.watching(told.append):
        async with Agent().realtime(chain(_asking([], gate))).session() as session:
            await session.send("Greet them.")
            await ask(session)
            async with asyncio.timeout(5):
                while connection.WARMING not in told:
                    await asyncio.sleep(0.01)
                gate.set()
                while told.count(connection.READING) < 2:
                    await asyncio.sleep(0.01)

    assert told[:3] == [connection.READING, connection.HEARING, connection.WARMING]


def _hearing(*heard: str) -> Any:
    """Hears each turn as the next of ``heard``."""
    left = list(heard)

    async def hear(pcm: bytes) -> str:
        return left.pop(0)

    return hear


async def test_a_question_waits_for_the_opening_so_it_reads_from_its_cache() -> None:
    """Sent beside the opening's read, the question read the whole prompt
    again as it ran, and both crawled (2026-11-21): the cache is kept only
    once a request ends. Spoken over before its first word, the opening
    carries on; the question is read as it ends, under its greeting, not
    once that has played."""
    gate = asyncio.Event()
    asked: list[list[str]] = []
    model = chain(_asking(asked, gate), _saying(30))
    async with Agent().realtime(model).session() as session:
        await session.send("Greet them.")
        await until(lambda: bool(asked))
        await ask(session)
        await asyncio.sleep(0.1)
        assert len(asked) == 1
        gate.set()
        await until(lambda: len(asked) == 2)

    assert asked[1][-1] == "What is in checking?"
    assert "Greet them." in asked[1]


def _asking(
    asked: list[list[str]], gate: asyncio.Event | None = None, answer: str = "Fine."
) -> Any:
    """A brain that notes the words of each request (a user-prompt part
    each), then says ``answer``; the first waits on ``gate`` when given."""

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        asked.append(
            [
                str(part.content)
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if part.part_kind == "user-prompt"
            ]
        )
        if gate is not None and len(asked) == 1:
            await gate.wait()
        yield answer

    return brain


async def test_an_answer_not_yet_said_gives_way_to_more_words() -> None:
    """ "Um" was answered while the caller went on, and the answer to what
    they went on to say waited behind it (2026-11-22): an answer that has
    said nothing yet is dropped unheard when they speak again, and its
    question asked again with what they add, as one."""
    asked: list[list[str]] = []
    model = chain(
        _asking(asked, asyncio.Event()),
        hear=_hearing("Can you show me", "the spending chart?"),
    )
    async with Agent().realtime(model).session() as session:
        await ask(session)
        await until(lambda: bool(asked))
        await ask(session)
        events = await _to_the_end(session)

    assert not any(isinstance(e, RealtimeResponseInterruptedEvent) for e in events)
    # Asked again as one, not twice over.
    assert asked == [
        ["Can you show me"],
        ["Can you show me the spending chart?"],
    ]


def _saying(seconds: float) -> Any:
    """A voice whose every sentence lasts ``seconds``."""

    async def say(sentence: str) -> AsyncIterator[bytes]:
        yield bytes(int(voice.OUTPUT_RATE * seconds) * 2)  # PCM16

    return say


@pytest.mark.parametrize(
    "stop",
    [
        lambda call: call.send(BinaryContent(said(), media_type="audio/pcm")),
        lambda call: call.interrupt(),
    ],
    ids=["spoken-over", "told-to-stop"],
)
async def test_an_answer_written_but_not_yet_said_is_cut_off(
    stop: Callable[[Any], Awaitable[Any]],
) -> None:
    """A fast model has written its whole answer while the first sentence
    still plays: told to stop, she talked on to the end of it, the reply
    no longer in flight to cut (Splash, 2026-12-06). What is not yet heard
    is dropped all the same."""
    async with Agent().realtime(chain(_asking([]), _saying(30))).session() as session:
        await ask(session)
        async with asyncio.timeout(5):  # never told, it waits here
            async for event in session:
                if isinstance(event, RealtimeTurnCompleteEvent):
                    await stop(session)
                if isinstance(event, RealtimeResponseInterruptedEvent):
                    break


async def test_an_answer_heard_to_its_end_is_not_cut_off() -> None:
    kinds: list[str] = []
    async with Agent().realtime(chain(_asking([]))).session() as session:
        await ask(session)
        async with asyncio.timeout(5):
            async for event in session:
                kinds.append(type(event).__name__)
                if isinstance(event, RealtimeTurnCompleteEvent):
                    if kinds.count("RealtimeTurnCompleteEvent") == 2:
                        break
                    await asyncio.sleep(0.05)  # said: its audio is a moment long
                    await ask(session)

    assert "RealtimeResponseInterruptedEvent" not in kinds


async def test_words_told_beside_the_call_wait_for_what_she_is_saying() -> None:
    """An approval made on a card as she read an answer out was answered
    at once, under the answer still being said (2026-12-06): told beside
    the call, words are asked once she has said what she is saying."""
    asked: list[list[str]] = []
    at: list[float] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        at.append(asyncio.get_running_loop().time())
        async for piece in _asking(asked)(messages, info):
            yield piece

    async with Agent().realtime(chain(brain, _saying(0.6))).session() as session:
        await session.send("Greet them.")
        async with asyncio.timeout(5):
            async for event in session:
                if isinstance(event, RealtimeTurnCompleteEvent):
                    if len(asked) == 2:
                        break
                    session.enqueue("They approved the change.")

    assert asked[1][-1] == "They approved the change."
    assert at[1] - at[0] >= 0.5


async def test_words_told_join_what_the_caller_says_over_her() -> None:
    """Spoken over while told words wait, she answers both as one: the
    wait is over with what she was saying, not left to run out and answer
    the told words alone ahead of the caller's."""
    asked: list[list[str]] = []

    async def hear(pcm: bytes) -> str:
        await asyncio.sleep(0.8)  # past where what she was saying would end
        return "What is in checking?"

    model = chain(_asking(asked), _saying(0.6), hear)
    async with Agent().realtime(model).session() as session:
        await session.send("Greet them.")
        async with asyncio.timeout(5):
            async for event in session:
                if isinstance(event, RealtimeTurnCompleteEvent):
                    if len(asked) == 2:
                        break
                    session.enqueue("They approved the change.")
                    await asyncio.sleep(0.1)
                    await ask(session)

    assert asked[1][-1] == "They approved the change. What is in checking?"


async def test_an_answer_cut_off_before_it_starts_still_owes_its_question() -> None:
    """Their words landing as they start to speak again: the answer is
    stopped before its first step, and was owed to nobody after (a cough
    next, and the question was never answered). Nor is it told as cut off,
    with nothing of it said."""
    conn = connection.CascadeConnection(
        chain(_brain), [], None, ModelRequestParameters()
    )
    conn._voice.spoke = True  # the answer before this one was said
    conn._unasked, conn._owed = ["What is in checking?"], True
    conn._answer()
    await conn._cut_off()

    assert (conn._owed, conn._unasked) == (True, ["What is in checking?"])
    assert conn._events.empty()
    await conn.close()


async def test_a_turn_of_only_um_waits_for_the_words_after_it() -> None:
    """ "Um" and "Hm." were each answered ("No rush, take your time")
    while the caller gathered the question (2026-11-22)."""
    asked: list[list[str]] = []
    model = chain(_asking(asked), hear=_hearing("Um.", "Hm, show me checking."))
    async with Agent().realtime(model).session() as session:
        await ask(session)
        await asyncio.sleep(0.1)
        assert asked == []
        await ask(session)
        await _to_the_end(session)

    assert asked == [["Um. Hm, show me checking."]]


async def test_a_script_function_called_as_a_tool_runs_in_a_script() -> None:
    """On a call she sent ``web_search`` as a tool of its own and told the
    caller she could not reach the web; a call runs no model-request
    hooks, so the cascade sends it as the script it meant, as typed."""
    from app.services.ai.domains.chat.agent_loader import agent_capabilities
    from app.services.ai.domains.chat.tools import resolve_tools
    from tests.services.ai.test_agent_loader import a_script_function

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        returned = [
            str(part.content)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returned:
            yield {
                0: DeltaToolCall(
                    "find_page", '{"query": "hard cider"}', tool_call_id="c1"
                )
            }
            return
        yield returned[-1] if returned else "ok"

    with a_script_function() as config:
        agent = Agent(
            tools=resolve_tools(config.tool_names),
            capabilities=agent_capabilities(config),
        )
        async with agent.realtime(chain(brain)).session() as session:
            await ask(session)
            await _to_the_end(session)

    returns = [str(part.content) for part in _parts(session, ToolReturnPart)]
    assert any("page about hard cider" in r for r in returns), returns


async def test_she_says_nothing_after_hanging_up() -> None:
    """Asked again once ``end_call`` returned, she said "The call has
    wrapped up - nothing further to add." after her goodbye (2026-12-08):
    the goodbye is her last word, so its result asks for no answer."""
    from app.services.ai.domains.voice.call_turns import end_call

    asked: list[int] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        asked.append(len(messages))
        if len(asked) > 1:
            yield "The call has wrapped up."
            return
        yield "Take care!"
        yield {0: DeltaToolCall("end_call", "{}", tool_call_id="bye")}

    agent = Agent(tools=[end_call])
    async with agent.realtime(chain(brain)).session() as session:
        await ask(session)
        events = await _to_the_end(session, within=1)  # the turn ends, kept whole

    assert len(asked) == 1
    assert _voiced(events) == [b"Take care!"]


async def test_words_written_beside_a_tool_call_are_not_said() -> None:
    """On a Build a stack call she wrote a line before each of six scripts
    ("Let me read the menu more carefully") and every one was said, so the
    caller heard her work it out (2026-12-13). Only the answer is said, and
    the history she reads holds only what was."""
    read: list[list[ModelMessage]] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        read.append(list(messages))
        async for piece in _brain(messages, info, aside="Let me look that up. "):
            yield piece

    async with _agent().realtime(chain(brain)).session() as session:
        await ask(session)
        events = await _to_the_end(session)

    assert _voiced(events) == [b"Your checking has 42 dollars.", b"Nothing else moved."]
    assert "Let me look that up" not in str(read[-1])


async def test_an_answer_written_beside_her_last_tool_is_said_if_she_says_no_more() -> (
    None
):
    """She wrote the answer beside her last tool call, and the reply after
    returned nothing: held until then, it is cleaned like any answer, said,
    and kept as what the history holds. A newer tool call's words replace
    earlier ones."""
    step = 0
    read: list[list[ModelMessage]] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        nonlocal step
        step += 1
        read.append(list(messages))
        if step == 1:
            yield "Let me look that up. "
            yield {0: DeltaToolCall("balance", "{}", tool_call_id="call-1")}
        elif step == 2:
            yield "Your checking has **42** dollars. Want me to check savings?"
            yield {0: DeltaToolCall("balance", "{}", tool_call_id="call-2")}
        elif step == 3:
            yield ""
        else:
            yield "Nothing else moved."

    async with _agent().realtime(chain(brain)).session() as session:
        await ask(session)
        events = await _to_the_end(session)
        await ask(session)
        await _to_the_end(session)

    assert _voiced(events) == [b"Your checking has 42 dollars."]
    said = [
        part.content
        for message in read[-1]
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, TextPart)
    ]
    assert said == ["Your checking has 42 dollars."]


@pytest.mark.parametrize("forget", ["cut_off", "asked", "next_tool", "next_words"])
async def test_held_words_beside_a_tool_call_are_forgotten(forget: str) -> None:
    """Words dropped beside a tool call are never said after the caller
    speaks over her, asks something new, another tool is called without
    words, or the next reply has words of its own."""
    calls = 0

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            yield "Old answer."
            yield {0: DeltaToolCall("balance", "{}", tool_call_id="c1")}
        elif forget == "next_tool" and calls == 2:
            yield {0: DeltaToolCall("balance", "{}", tool_call_id="c2")}
        elif forget == "next_words" and calls == 2:
            yield "Fresh answer."
        else:
            yield ""

    conn = connection.CascadeConnection(
        chain(brain), [], None, ModelRequestParameters()
    )
    first = await conn._written()
    assert not first.text
    if forget == "cut_off":
        await conn._cut_off()
    elif forget == "asked":
        conn._asked("Something new.")
    elif forget == "next_tool":
        second = await conn._written()
        assert not second.text
    last = await conn._written()
    if forget == "next_words":
        assert last.text == "Fresh answer."
    else:
        assert not last.text
    await conn.close()


async def test_she_cannot_hang_up_before_the_caller_is_heard() -> None:
    """On a chain call a local model called ``end_call`` with its greeting,
    and the call hung up as the caller began to speak (2026-12-17); GPT-Live
    did the same. ``end_call`` refuses until the caller has been heard, so
    the call goes on, and her goodbye once they have spoken ends it."""
    from app.services.ai.domains.voice.call_turns import end_call

    replies = 0
    read: list[ModelMessage] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        nonlocal replies
        replies += 1
        read[:] = messages
        yield "Hello!" if replies == 1 else "Bye!"
        yield {0: DeltaToolCall("end_call", "{}", tool_call_id=f"bye-{replies}")}

    events: list[Any] = []
    agent = Agent(tools=[end_call])
    async with agent.realtime(chain(brain)).session() as session:
        # Refused twice: a refusal spends no retries.
        for cue in ("Greet them.", "Say goodbye."):
            await session.send(cue)
            events += await _to_the_end(session)
        await ask(session)
        events += await _to_the_end(session)

    ended = [e.part for e in events if isinstance(e, FunctionToolResultEvent)]
    assert [part.outcome for part in ended] == ["failed", "failed", "success"]
    # She reads her refusals back as refusals, not as calls that worked.
    returned = [
        part.outcome
        for message in read
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert returned == ["failed", "failed"]


@pytest.mark.parametrize("rules_last", [False, True])
async def test_her_prompt_is_read_once_and_last_by_a_local_model(
    rules_last: bool,
) -> None:
    """Every request of a call, the one after a tool too, carries her prompt
    once. A local model follows what a prompt closes on, and the tools' text
    (three times her prompt) closed it: there her prompt goes after it."""
    read: list[str] = []

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        standing = [
            part.content
            for message in messages
            for part in message.parts
            if isinstance(part, SystemPromptPart)
        ]
        read.append("\n".join([*standing, info.instructions or ""]))
        async for piece in _brain(messages, info):
            yield piece

    agent = _agent(system_prompt="I'm Illiana. HER RULES")

    @agent.instructions
    def tools_text() -> str:
        return "TOOLS TEXT"

    realtime = agent.realtime(
        chain(brain, rules_last=rules_last), instructions="THREAD SO FAR"
    )
    async with realtime.session() as session:
        await ask(session)
        await _to_the_end(session)

    assert len(read) == 2
    for text in read:
        assert text.count("HER RULES") == 1
        order = sorted(("HER RULES", "THREAD SO FAR", "TOOLS TEXT"), key=text.index)
        last = ["TOOLS TEXT", "THREAD SO FAR", "HER RULES"]
        assert order == (last if rules_last else last[::-1])
        # Read last, "I'm Illiana" is the line before the caller's words.
        assert ("You are Illiana." in text) is rules_last


async def test_a_local_brain_reads_her_rules_last(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hosted one keeps them first, where its provider caches them."""
    from app.core.config import settings

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    ai = SimpleNamespace(stt=None, tts=None)
    local = await for_call(ai, "ollama:qwen3.8:27b", user_id=None)
    hosted = await for_call(ai, "openai:gpt-5.5", user_id=None)

    assert local.rules_last and not hosted.rules_last


async def test_a_sentence_is_heard_as_it_is_made() -> None:
    """Each sentence waited for all of its audio, two to six seconds of a
    local voice's (2026-12-22): its first piece plays while the rest is
    still being made, its words told once and ahead of it."""
    told: list[Any] = []
    at_the_second: list[Any] = []

    async def made(sentence: str) -> AsyncIterator[bytes]:
        yield bytes(4)
        at_the_second.extend(told)
        yield bytes(6)

    said: list[str] = []
    await voice.Voice(made, told.append).say("Hello.", said)

    kinds = [type(one).__name__ for one in told]
    assert len(at_the_second) == 2  # her words and the first piece, already out
    assert kinds == ["OutputTranscript", "AudioDelta", "AudioDelta"]
    assert said == ["Hello."]


@pytest.mark.parametrize("cut", [1, 7, 4096])
async def test_a_streamed_wav_plays_whole_however_it_is_cut(cut: int) -> None:
    sound = bytes(range(200))
    wav = realtime.wav(sound, streamed=True)

    async def arriving() -> AsyncIterator[bytes]:
        for start in range(0, len(wav), cut):
            yield wav[start : start + cut]

    pieces = [one async for one in call.pcm_at(realtime.RATE, arriving())]

    assert b"".join(pieces) == sound
    assert all(len(one) % 2 == 0 for one in pieces)


def test_an_answer_is_heard_without_its_markup() -> None:
    """She wrote a figure in bold and a list in bullets, for the ear
    (2026-12-22)."""
    written = ModelResponse(
        parts=[TextPart("You have **two** left:\n- **Income** proof\n- Statements")]
    )

    assert as_heard(written).text == "You have two left: Income proof. Statements"


async def test_a_voice_that_answers_with_no_sound_is_down() -> None:
    """An MP3, or nothing: silence, and nobody told she could not speak."""

    async def answered(body: bytes) -> AsyncIterator[bytes]:
        yield body

    for body in (b"", b"ID3 an mp3", realtime.wav(b"")):
        with pytest.raises(ValueError, match="no WAV sound"):
            [one async for one in call.pcm_at(realtime.RATE, answered(body))]


async def test_what_follows_the_sound_in_a_wav_is_not_played() -> None:
    async def answered() -> AsyncIterator[bytes]:
        yield realtime.wav(bytes(8)) + b"LIST\x04\x00\x00\x00name"

    pieces = [one async for one in call.pcm_at(realtime.RATE, answered())]

    assert b"".join(pieces) == bytes(8)


async def test_a_chain_call_speaks_in_the_calls_voice_not_the_installs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each chain call given its own voice settings builds its own TTS
    without touching ``ai.tts`` or shared settings."""
    from app.core.config import settings

    heard_tts: list[tuple[str, str, str | None]] = []

    class _FakeTTS:
        def __init__(self, voice_settings: Any) -> None:
            self._voice = voice_settings.TTS_VOICE

        async def synthesize_stream(
            self, line: Any, user_id: str | None = None
        ) -> AsyncIterator[bytes]:
            heard_tts.append((self._voice, line.text, user_id))
            yield realtime.wav(bytes(2 * 12_000), 12_000)

    async def install_tts(
        line: Any, user_id: str | None = None
    ) -> AsyncIterator[bytes]:
        heard_tts.append(("install", line.text, user_id))
        yield realtime.wav(bytes(2 * 12_000), 12_000)

    monkeypatch.setattr(call, "TTSService", _FakeTTS)
    ai = SimpleNamespace(
        stt=SimpleNamespace(),
        tts=SimpleNamespace(synthesize_stream=install_tts),
    )
    voice_a = SimpleNamespace(
        TTS_PROVIDER="openai", TTS_VOICE="nova", VOICE_PROFILE="Nova"
    )
    voice_b = SimpleNamespace(
        TTS_PROVIDER="gemini", TTS_VOICE="Kore", VOICE_PROFILE="Kore"
    )

    m_a, m_b, m_install = await asyncio.gather(
        for_call(ai, "ollama:qwen3.8:27b", user_id="u1", voice=voice_a),
        for_call(ai, "ollama:qwen3.8:27b", user_id="u2", voice=voice_b),
        for_call(ai, "ollama:qwen3.8:27b", user_id="u3"),
    )

    assert m_a.down == "OpenAI stopped: Nova cannot speak"
    assert m_b.down == "Gemini stopped: Kore cannot speak"

    async def speak(model: CascadeRealtimeModel, text: str) -> bytes:
        return b"".join([piece async for piece in model._say(text)])

    await asyncio.gather(
        speak(m_a, "One."), speak(m_b, "Two."), speak(m_install, "Three.")
    )

    assert set(heard_tts) == {
        ("nova", "One.", "u1"),
        ("Kore", "Two.", "u2"),
        ("install", "Three.", "u3"),
    }
    assert settings.TTS_VOICE != "nova"


async def test_a_silent_hearing_server_times_out_as_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hearing server that holds a turn forever fails at ``HEAR_SECONDS``
    and reaches the caller in ``_deaf``'s words instead of staying silent."""
    assert call.HEAR_SECONDS == 30.0
    monkeypatch.setattr(call, "HEAR_SECONDS", 0.05)

    async def hangs(audio: Any, user_id: str | None = None) -> Any:
        await asyncio.Future()

    ai = SimpleNamespace(
        stt=SimpleNamespace(transcribe=hangs),
        tts=SimpleNamespace(),
    )
    model = await for_call(ai, "ollama:qwen3.8:27b", user_id="u1")
    model._ear = ear

    told: list[str] = []
    with voice.notices.watching(told.append):
        async with Agent().realtime(model).session() as session:
            await ask(session)
            await until(lambda: bool(told))

    assert told == [model.deaf]


async def test_a_silent_speech_server_times_out_as_an_outage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A speech server that never sends its first audio fails at
    ``speech_server.SAY_SECONDS`` and tells the caller in ``_down``'s words."""
    monkeypatch.setattr(speech_server, "SAY_SECONDS", 0.05)

    async def hangs(line: Any, user_id: str | None = None) -> AsyncIterator[bytes]:
        await asyncio.Future()
        yield b""

    ai = SimpleNamespace(
        stt=SimpleNamespace(),
        tts=SimpleNamespace(synthesize_stream=hangs),
    )
    model = await for_call(ai, "ollama:qwen3.8:27b", user_id="u1")

    told: list[str] = []
    said_lines: list[str] = []
    with voice.notices.watching(told.append):
        async with asyncio.timeout(1.0):
            await voice.Voice(model._say, lambda _: None, model.down).say(
                "Hello.", said_lines
            )

    assert told == [model.down]
    assert said_lines == ["Hello."]


async def test_a_slow_sentence_finishes_once_its_first_audio_arrives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once a sentence's first audio arrives, the rest of the stream has no
    timeout limit."""
    monkeypatch.setattr(speech_server, "SAY_SECONDS", 0.05)
    first, second = b"\x01\x02" * 8, b"\x03\x04" * 8

    async def slow(line: Any, user_id: str | None = None) -> AsyncIterator[bytes]:
        yield realtime.wav(first, streamed=True)
        await asyncio.sleep(0.15)
        yield second

    ai = SimpleNamespace(
        stt=SimpleNamespace(),
        tts=SimpleNamespace(synthesize_stream=slow),
    )
    model = await for_call(ai, "ollama:qwen3.8:27b", user_id="u1")

    told: list[str] = []
    with voice.notices.watching(told.append):
        pieces = [piece async for piece in model._say("Hello.")]

    assert told == []
    assert b"".join(pieces) == first + second
