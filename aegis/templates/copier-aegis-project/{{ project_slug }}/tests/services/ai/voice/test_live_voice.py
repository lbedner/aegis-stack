"""A voice spoken to in text (``live_voice``): one realtime call put a
question at a time, her answer heard as it is made and its words given
back once said. The meeting bot answers in a call this way."""

from __future__ import annotations

import asyncio
from contextlib import AbstractAsyncContextManager
from contextvars import ContextVar
import time
from typing import Any

from pydantic_ai.messages import PartEndEvent, RealtimeTurnCompleteEvent, SpeechPart
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.ai.service import ai_service
from app.services.ai.domains.spend import recording as usage_recording
from app.services.ai.domains.voice import live_voice as module
from app.services.ai.domains.voice import realtime_calls
from app.services.ai.domains.voice.live_voice import LiveVoice, live_voice
from app.services.ai.models.voice import VoiceProfile
from tests._realtime import ENGINE, VOICE, BrokenRealtime, FakeRealtime
from tests._session import opens

ANSWER = [
    PartEndEvent(
        index=0, part=SpeechPart(speaker="assistant", transcript="Sam owns billing.")
    ),
    RealtimeTurnCompleteEvent(),
]


def _her(
    session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    realtime: Any,
    played: list[Any],
    built: dict[str, Any] | None = None,
    ended: asyncio.Event | None = None,
    instructions: str | None = None,
    owner_user_id: int | None = None,
) -> AbstractAsyncContextManager[LiveVoice | None]:
    """Her live voice on ``realtime`` as the engine's call (a list: one per
    call, in turn), its audio kept, what she was built with in ``built``, and
    ``ended`` set as the provider ends one."""
    monkeypatch.setattr(usage_recording, "get_async_session", opens(session))
    calls = realtime if isinstance(realtime, list) else None

    async def realtime_for(*args: Any, **kwargs: Any) -> Any:
        (built if built is not None else {}).update(kwargs)
        return (calls.pop(0) if calls is not None else realtime), "assistant"

    async def play(chunk: bytes, rate: int) -> None:
        played.append((chunk, rate))

    async def on_end() -> None:
        if ended is not None:
            ended.set()

    monkeypatch.setattr(realtime_calls, "realtime_for", realtime_for)
    return live_voice(
        ai_service,
        ledger=session,
        engine=ENGINE,
        play=play,
        surface="meetings",
        user_id="7",
        owner_user_id=owner_user_id,
        on_end=on_end,
        instructions=instructions,
    )


pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)  # a saved turn, read back


async def test_a_question_is_answered_aloud_and_its_words_given_back(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    played: list[Any] = []
    built: dict[str, Any] = {}
    realtime = FakeRealtime(ANSWER, after_text=True)

    async with _her(async_db_session, monkeypatch, realtime, played, built) as voice:
        assert voice is not None
        said = await voice.ask("Who owns billing?")

    assert said == "Sam owns billing." and voice.spoke(said)
    assert realtime.live.sent == ["Who owns billing?"]
    assert played == [(VOICE, 24_000)]  # heard as it was made, at its rate
    assert built["hang_up"] is False  # a "thanks" must not end her
    assert not voice.open  # closed with the meeting


async def test_gpt_live_spoken_to_in_text_is_never_opened(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GPT-Live listens and talks at once: asked a question as text it says
    nothing until its session expires, so there is no voice of it to speak
    to in text, under whatever key its engine row has."""
    from types import SimpleNamespace

    built: dict[str, Any] = {}
    gpt_live = SimpleNamespace(
        **{
            **vars(ENGINE),
            "key": "calls",
            "llm": SimpleNamespace(
                model_id="gpt-live-1", served_by=SimpleNamespace(slug="openai")
            ),
        }
    )

    async def realtime_for(*args: Any, **kwargs: Any) -> Any:
        built.update(kwargs)
        return FakeRealtime([], after_text=True), "assistant"

    monkeypatch.setattr(realtime_calls, "realtime_for", realtime_for)

    async def play(chunk: bytes, rate: int) -> None:
        pass

    async with live_voice(
        ai_service,
        ledger=async_db_session,
        engine=gpt_live,
        play=play,
        surface="meetings",
    ) as voice:
        assert voice is None
    assert built == {}


async def test_her_call_is_its_owners(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A meeting's call is its owner's: she is built for them and her tools
    run as them for the call's length (``drive`` binds the owner afresh,
    so one it is not given is no one)."""
    built: dict[str, Any] = {}
    driven: dict[str, Any] = {}
    real_drive = module.drive

    async def drive(*args: Any, **kwargs: Any) -> Any:
        driven.update(kwargs)
        return await real_drive(*args, **kwargs)

    monkeypatch.setattr(module, "drive", drive)
    realtime = FakeRealtime([], after_text=True)
    async with _her(
        async_db_session, monkeypatch, realtime, [], built, owner_user_id=7
    ):
        pass

    assert built["owner_user_id"] == 7
    assert driven["owner_user_id"] == 7


async def test_with_no_voice_given_she_speaks_the_active_one(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker or bot never ran the webserver's startup: its settings
    hold no voice map. She sounds as the active voice all the same."""
    from tests._voice_catalog import no_voices

    await no_voices(async_db_session)
    async_db_session.add(
        VoiceProfile(name="Hers", is_active=True, tts_provider="openai", voice="cedar")
    )
    await async_db_session.commit()
    built: dict[str, Any] = {}
    async with _her(
        async_db_session, monkeypatch, FakeRealtime([], after_text=True), [], built
    ):
        pass

    assert built["voice"].TTS_VOICE == "cedar"


async def test_how_she_talks_is_the_callers_else_the_engines(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The engine's call manners are for a call with one person; a caller
    with others in it (a meeting) gives its own."""
    for given, used in ((None, ENGINE.instructions), ("## A MEETING", "## A MEETING")):
        built: dict[str, Any] = {}
        realtime = FakeRealtime([], after_text=True)
        async with _her(
            async_db_session, monkeypatch, realtime, [], built, instructions=given
        ):
            pass
        assert built["instructions"] == used


async def test_told_to_stop_her_answer_is_cut_off_and_she_stays_on(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stopped mid-answer: the provider cancels it where it was heard to,
    the question owed is answered with nothing, and the call stays up for
    the next one."""
    realtime = FakeRealtime([], after_text=True)  # still answering

    async with _her(async_db_session, monkeypatch, realtime, []) as voice:
        assert voice is not None
        asking = asyncio.create_task(voice.ask("Who owns billing?"))
        while not realtime.live.sent:
            await asyncio.sleep(0.01)

        await voice.stop()

        assert await asyncio.wait_for(asking, 1) == ""
        assert realtime.live.interrupted == [0]
        assert voice.open


async def test_a_call_the_provider_ends_is_opened_again_for_the_next_question(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The provider ends it (Gemini Live closes a call idle for two minutes,
    2026-11-24): the bot closes its mic, and the next question opens a new
    call into the same conversation, told the meeting afresh."""
    dropped = FakeRealtime([], after_text=True)
    again = FakeRealtime(ANSWER, after_text=True)
    built: dict[str, Any] = {}
    ended = asyncio.Event()

    async with _her(
        async_db_session, monkeypatch, [dropped, again], [], built, ended=ended
    ) as voice:
        assert voice is not None
        first = built["conversation"]
        voice.told.add("A: hello")
        await dropped.live.close()
        await asyncio.wait_for(ended.wait(), 5)

        assert voice.open  # still hers to ask
        assert await voice.ask("Who owns billing?") == "Sam owns billing."
        assert again.live.sent == ["Who owns billing?"]
        assert built["conversation"] is first
        assert voice.told == set()  # the new call has heard nothing yet


async def test_a_call_opened_again_is_not_the_questions_that_opened_it(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What she does in the new call is the call's, as in the first: under
    the question that opened it again, every later step was that one's."""
    question: ContextVar[str | None] = ContextVar("question", default=None)
    seen: list[str | None] = []
    drive = module.drive

    async def watched(*args: Any, **kwargs: Any) -> str:
        seen.append(question.get())
        return await drive(*args, **kwargs)

    monkeypatch.setattr(module, "drive", watched)
    dropped = FakeRealtime([], after_text=True)
    again = FakeRealtime(ANSWER, after_text=True)
    ended = asyncio.Event()

    calls = [dropped, again]
    async with _her(async_db_session, monkeypatch, calls, [], ended=ended) as voice:
        assert voice is not None
        await dropped.live.close()
        await asyncio.wait_for(ended.wait(), 5)
        question.set("who owns billing")
        await voice.ask("Who owns billing?")

    assert seen == [None, None]


async def test_two_questions_after_a_drop_open_one_call(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two lines put to her at once once the call dropped: one new call,
    not one each (a second would be left open, talking over the first)."""
    dropped = FakeRealtime([], after_text=True)
    again = FakeRealtime(ANSWER, after_text=True)
    spare = FakeRealtime(ANSWER, after_text=True)
    ended = asyncio.Event()
    calls = [dropped, again, spare]

    async with _her(async_db_session, monkeypatch, calls, [], ended=ended) as voice:
        assert voice is not None
        await dropped.live.close()
        await asyncio.wait_for(ended.wait(), 5)

        await asyncio.wait_for(asyncio.gather(voice.up(), voice.up()), 10)

        assert calls == [spare]  # opened once


async def test_a_call_that_cannot_open_again_is_over(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dropped, and refused when opened again: asks fail for the old way."""
    dropped = FakeRealtime([], after_text=True)
    ended = asyncio.Event()

    async with _her(
        async_db_session, monkeypatch, [dropped, BrokenRealtime()], [], ended=ended
    ) as voice:
        assert voice is not None
        await dropped.live.close()
        await asyncio.wait_for(ended.wait(), 5)

        with pytest.raises(RuntimeError):
            await voice.ask("Who owns billing?")
        assert not voice.open


async def test_an_answer_too_slow_to_come_ends_her_live_call(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given up on, an answer must not play on or land on the next question:
    the call ends (the next question opens a new one), and the answer is
    made the old way."""
    monkeypatch.setattr(module, "ANSWER_SECONDS", 0.05)
    slow = FakeRealtime([], after_text=True)  # never answers
    again = FakeRealtime(ANSWER, after_text=True)

    async with _her(async_db_session, monkeypatch, [slow, again], []) as voice:
        assert voice is not None
        with pytest.raises(TimeoutError):
            await voice.ask("Who owns billing?")

        assert slow.live._flag("_closed").is_set()
        assert await voice.ask("Who owns billing?") == "Sam owns billing."


async def test_a_call_that_cannot_come_up_is_given_up_at_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused as it opens, she answers the old way straight off, not after
    waiting out ``OPEN_SECONDS`` while no caption is read."""
    monkeypatch.setattr(module, "OPEN_SECONDS", 30.0)
    began = time.monotonic()

    async with _her(async_db_session, monkeypatch, BrokenRealtime(), []) as voice:
        assert voice is None

    assert time.monotonic() - began < 5
