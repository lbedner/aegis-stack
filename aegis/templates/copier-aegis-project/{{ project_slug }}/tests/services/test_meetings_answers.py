"""Questions put to the bot by name, answered out loud in the call
(``bot.answers``): it says her answer in the chat and aloud when its run
is done, and that it is looking it up only once she starts to."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.runner.models import RunnerRun
from app.services.meetings.domains.actions import registry, runs
from app.services.meetings.domains.actions.live import BESIDE_A_CARD, IN_A_MEETING
from app.services.meetings.domains.actions.registry import ANSWERS
from app.services.meetings.domains.bot import answers, voice
from app.services.meetings.domains.bot.meet import CallState
from tests._meetings import (
    FakeCall,
    FakeLive,
    an_action,
    asked_a_question,
    her_answer,
    hold_the_answers,
)

# A question put to the bot (it joins as "Notes").
HER = (("Dana", "Hey Notes, who owns billing?"),)
BILLING = "Sam owns billing."


@pytest.fixture
def voiced(monkeypatch: pytest.MonkeyPatch) -> None:
    """Speech made from the words, to tell what was said aloud; her answer,
    asked as the line is said, held, not run."""

    async def spoken(text: str, voice: Any) -> bytes | None:
        return None if voice is None else text.encode()

    monkeypatch.setattr(answers, "spoken", spoken)
    hold_the_answers(monkeypatch)
    if registry.action_named(registry.ANSWERS) is None:  # a stack without her
        an_action(monkeypatch, registry.ANSWERS, _unused)


async def _unused(prompt: str, owner_user_id: int | None) -> registry.AppAnswer:
    raise AssertionError("her answer is held here, never run")


@dataclass
class Asked:
    """``HER`` put to the bot (``moment``) in a call it answers in."""

    db: AsyncSession
    call: FakeCall
    answering: answers.Answers
    moment: int

    async def hears(self, *kinds: str) -> None:
        """What is said next, each of ``kinds`` a line of its own after hers."""
        made = [(self.moment + n, kind) for n, kind in enumerate(kinds, 1)]
        self.moment += len(made)
        await self.answering.heard(self.db, made)

    async def looks(self) -> None:
        """The bot's next look, and what it says of it said."""
        await self.answering.answer(self.db)
        await self.answering.said()

    async def back(self, said: str, status: str = "done") -> None:
        """Her answer is back, seen at the next look."""
        await her_answer(self.db, status, said)
        await self.looks()


Put = Callable[..., Awaitable[Asked]]


@pytest.fixture
async def put_to_her(
    async_db_session: AsyncSession, voiced: None
) -> AsyncIterator[Put]:
    """``HER`` heard in ``call`` (one that never ends, unless given), to be
    answered in ``voice``, live where ``live`` is."""
    asked: list[Asked] = []

    async def put(
        call: FakeCall | None = None, voice: str | None = "hers", live: Any = None
    ) -> Asked:
        _, moment = await asked_a_question(async_db_session, lines=HER)
        call = call or FakeCall([CallState.IN_CALL])
        answering = answers.Answers(call, voice=voice, live=live)
        asked.append(Asked(async_db_session, call, answering, moment))
        await answering.heard(async_db_session, [(moment, "addressed")])
        return asked[-1]

    yield put
    for each in asked:
        each.answering.close()


@pytest.mark.parametrize(
    ("said", "aloud"),
    [
        ("Sam owns billing.", [b"Sam owns billing."]),
        # Made a sentence at a time, the first played while the rest are made.
        ("Sam owns billing. Dana owns it.", [b"Sam owns billing.", b"Dana owns it."]),
    ],
)
async def test_an_answer_is_posted_at_once_and_spoken_a_sentence_at_a_time(
    put_to_her: Put, said: str, aloud: list[bytes]
) -> None:
    """Back with nothing looked up, it is just said, once; its speech never
    holds up the call: what she said is in the chat before it is heard."""
    her = await put_to_her()
    await her_answer(her.db, "done", said)

    await her.answering.answer(her.db)
    assert her.call.said == [said] and her.call.spoken == []
    await her.looks()

    assert her.call.said == [said] and her.call.spoken == aloud


async def test_until_her_answer_is_back_nothing_is_said(put_to_her: Put) -> None:
    """Asked whether she can hear, she takes a few seconds and looks nothing
    up for it. A run made here for something else (asked from the page)
    takes steps too: none of them is her looking up what was put to her."""
    her = await put_to_her()
    other = her.moment + 99

    await her.looks()
    assert her.answering.looking_up(other) == other
    await her.looks()

    assert her.call.spoken == [] and her.call.said == []


async def test_once_she_looks_it_up_she_says_so_once(put_to_her: Put) -> None:
    """A step of her turn (a tool call) while the answer is waited on: she
    says she is looking it up, once however many steps she takes."""
    her = await put_to_her()
    looking = answers.LOOKING.encode()

    her.answering.looking_up(her.moment, "leave_meeting")  # looks nothing up
    assert not her.answering.looked
    for _ in range(2):
        her.answering.looking_up(her.moment)
        await her.looks()
    assert her.call.spoken == [looking] and her.call.said == []
    await her.back("Sam owns billing.")

    assert her.call.spoken == [looking, b"Sam owns billing."]


@pytest.mark.parametrize("live", [False, True])
async def test_she_is_saying_her_answer_until_it_has_played(
    put_to_her: Put, live: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her answer is back before it is heard: she is saying it until the
    last of it has played, made into speech or said live."""
    her = await put_to_her(live=FakeLive(spoken=(BILLING,)) if live else None)
    loop = asyncio.get_running_loop()
    her.call.until = loop.time() + 60  # what plays
    await her.back(BILLING)

    assert her.answering.saying() == {her.moment}
    with monkeypatch.context() as later:
        later.setattr(loop, "time", lambda: her.call.until)
        assert her.answering.saying() == set()


async def test_her_mic_is_open_from_the_question_until_her_answer_has_played(
    put_to_her: Put,
) -> None:
    """Meet opens a mic late: opened as she spoke, each answer, and each
    sentence of one, lost its first words. It opens once a question is put
    to her and closes once the last of her answer has played."""
    quiet = answers.Answers(FakeCall([CallState.IN_CALL]), voice="hers")
    await quiet.mic()
    quiet.close()
    assert not quiet.call.mic_open

    her = await put_to_her()
    await her.answering.mic()
    assert her.call.mic_open
    await her.back("Sam owns billing. Dana owns search.")
    her.call.until = asyncio.get_running_loop().time() + 60
    await her.answering.mic()
    assert her.call.mic_open  # still playing
    her.call.until = float("-inf")
    await her.answering.mic()

    assert not her.call.mic_open


async def test_her_markdown_is_said_as_plain_sentences(put_to_her: Put) -> None:
    """She writes for a chat: a list or bold read aloud would be heard as
    symbols, and one sentence the length of the list."""
    pytest.importorskip("app.services.ai.domains.voice.spoken")
    her = await put_to_her()

    await her.back("- **Sam** owns billing.\n- Dana owns search.")

    assert her.call.spoken == [b"Sam owns billing.", b"Dana owns search."]


async def test_a_failed_answer_is_said_as_not_found_and_no_voice_types_it(
    put_to_her: Put,
) -> None:
    """Without a voice it types what it would have said."""
    her = await put_to_her(voice=None)

    await her.answering.heard(her.db, [(her.moment + 99, "question")])  # not hers
    await her.back("x", status="failed")

    assert her.call.said == [answers.NOT_FOUND] and her.call.spoken == []


async def test_what_cannot_be_played_does_not_silence_her(put_to_her: Put) -> None:
    """One thing the call will not play is lost, and logged: what she says
    after it, for the rest of the call, is still heard."""

    class Jammed(FakeCall):
        async def speak(self, audio: bytes) -> None:
            if audio == answers.LOOKING.encode():
                raise RuntimeError("the page is gone")
            await super().speak(audio)

    her = await put_to_her(Jammed([CallState.IN_CALL]))
    her.answering.looking_up(her.moment)
    await her.looks()

    await asyncio.wait_for(her.back(BILLING), 5)

    assert her.call.spoken == [BILLING.encode()]


async def test_with_nothing_to_answer_her_it_waits_on_nothing(
    async_db_session: AsyncSession, voiced: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A stack where nothing answers her (``answerer``: none) is never told
    "let me look that up" for an answer that will not come."""
    monkeypatch.setattr(answers, "answerer", lambda: None)
    call = FakeCall([CallState.IN_CALL])
    answering = answers.Answers(call, voice="hers")

    await answering.heard(async_db_session, [(1, "addressed")])

    assert answering.waiting == {}
    answering.close()


async def test_an_answer_she_said_live_is_posted_not_said_again(
    put_to_her: Put,
) -> None:
    """Live, she is heard as she makes the answer: it is posted in the chat
    and not made into speech again, and nothing is said while she thinks."""
    her = await put_to_her(live=FakeLive(spoken=(BILLING,)))

    her.answering.looking_up(None)  # a step of her live call's
    await her.looks()  # looking, but she is talking already
    await her.back(BILLING)

    assert her.call.said == [BILLING] and her.call.spoken == []


async def test_her_live_engine_is_her_voice_profiles_where_she_answers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bot runs in a worker, where the settings are the .env's, not the
    voice profile's: the engine is the profile's (``voice_of``), and there
    is none to open where she is not the one answering."""

    asked: list[str] = []

    class Engines:
        async def resolve(self, session: Any, key: str) -> Any:
            asked.append(key)
            return SimpleNamespace(key=key)

    monkeypatch.setattr(voice, "answerer", lambda: ANSWERS)  # she answers
    monkeypatch.setattr(
        voice, "optional", lambda name: SimpleNamespace(live_engines=Engines())
    )
    profile = SimpleNamespace(VOICE_LIVE_ENGINE="gpt-realtime-2.1-mini")

    engine = await voice.live_engine_of(None, profile)  # type: ignore[arg-type]
    assert engine.key == "gpt-realtime-2.1-mini"
    assert asked == ["gpt-realtime-2.1-mini"]
    assert await voice.live_engine_of(None, None) is None  # type: ignore[arg-type]
    monkeypatch.setattr(voice, "answerer", lambda: "agent")  # a coding agent answers
    assert await voice.live_engine_of(None, profile) is None  # type: ignore[arg-type]


async def test_her_live_call_is_told_she_is_in_the_meeting(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her live call's manners are a meeting's (``IN_A_MEETING``), not a
    call with one person's: one of several, heard through the captions,
    seen as a card, so asked whether she can hear she says so."""

    told: dict[str, Any] = {}

    @asynccontextmanager
    async def live_voice(ai: Any, **how: Any) -> Any:
        told.update(how)
        yield None

    async def hush() -> None:
        return None

    ai = SimpleNamespace(live_voice=live_voice, AIService=lambda settings: object())
    monkeypatch.setattr(voice, "optional", lambda name: ai)
    call = SimpleNamespace(stream=None, hush=hush)
    her = SimpleNamespace(TTS_VOICE="marin")

    engine = SimpleNamespace(key="gpt-realtime-2.1")
    async with voice.live(call, her, engine, 5, async_db_session):
        pass

    assert told["instructions"] == IN_A_MEETING
    assert told["ledger"] is async_db_session  # the run's, for what it costs
    assert (told["user_id"], told["owner_user_id"]) == ("5", 5)  # the owner's


def test_in_a_meeting_holds_beside_a_card() -> None:
    """What she says beside a card is kept in ``BESIDE_A_CARD`` and held
    by ``IN_A_MEETING``."""
    assert BESIDE_A_CARD.strip()
    assert BESIDE_A_CARD in IN_A_MEETING


async def test_without_a_voice_there_is_no_live_voice(
    async_db_session: AsyncSession,
) -> None:
    call = FakeCall([CallState.IN_CALL])
    async with voice.live(call, None, None, None, async_db_session) as live:
        assert live is None and voice.LIVE.get() is None


@pytest.mark.parametrize(("seconds", "waited_for"), [(20.0, True), (0.0, False)])
async def test_asked_to_leave_she_finishes_what_she_is_saying_but_no_longer(
    put_to_her: Put, monkeypatch: pytest.MonkeyPatch, seconds: float, waited_for: bool
) -> None:
    """Her goodbye is an answer: owed, then playing. The bot waits for it,
    never past ``GOODBYE_SECONDS``, and for nothing where none is owed."""
    monkeypatch.setattr(answers, "GOODBYE_SECONDS", seconds)
    quiet = answers.Answers(FakeCall([CallState.IN_CALL]), voice="hers")
    quiet.close()

    her = await put_to_her()

    assert not quiet.finishing()
    assert her.answering.finishing() is waited_for


async def test_told_to_stop_she_drops_everything_and_listens_again(
    put_to_her: Put,
) -> None:
    """A stop while she answers: the answer owed is never said, what is
    playing is cut off, her live answer is stopped and her mic closed; the
    next question put to her is answered as ever."""
    live = FakeLive()
    her = await put_to_her(live=live)
    await her.answering.mic()

    await her.hears("stop")
    await her.looks()

    assert her.call.said == [] and her.call.spoken == []
    assert her.call.silenced and live.stopped and not her.call.mic_open
    assert her.answering.saying() == set() and not her.answering.waiting
    (run,) = (await her.db.exec(select(RunnerRun))).all()
    assert (run.status, run.result) == ("failed", runs.STOPPED)
    await her.hears("addressed")
    assert her.answering.waiting


class _Playing(FakeCall):
    """A call each sentence said into plays for the next of ``lengths``
    seconds, after what it plays already."""

    def __init__(self, *lengths: float) -> None:
        super().__init__([CallState.IN_CALL])
        self.lengths = list(lengths)

    async def speak(self, audio: bytes) -> None:
        await super().speak(audio)
        now = asyncio.get_running_loop().time()
        self.until = max(self.until, now) + self.lengths.pop(0)


async def test_cut_in_on_she_goes_quiet_and_goes_on_when_told(put_to_her: Put) -> None:
    """Talked over, she stops where she has been heard to and listens; told
    to go on, she says the rest, from the sentence she was cut off in."""
    call = _Playing(0.0, 60.0, 60.0)  # the first sentence heard already
    her = await put_to_her(call)
    await her.back("One. Two. Three.")

    await her.hears("cut_in")
    await her.answering.mic()
    assert call.silenced and not call.mic_open and her.answering.saying() == set()
    call.lengths = [1.0, 1.0]
    await her.hears("go_on")
    await her.answering.said()

    assert call.spoken == [b"One.", b"Two.", b"Three.", b"Two.", b"Three."]
    assert call.said == ["One. Two. Three."]  # in the chat once, all of it


async def test_a_question_after_a_cut_in_drops_the_rest(put_to_her: Put) -> None:
    """Cut in on with a new question, she answers that: what she was
    saying is not gone on with."""
    her = await put_to_her(_Playing(60.0, 60.0))
    await her.back("One. Two.")

    await her.hears("cut_in", "addressed")
    asked = her.moment
    await her.hears("go_on")
    await her.answering.said()

    assert her.call.spoken == [b"One.", b"Two."]
    assert asked in her.answering.waiting


async def test_told_to_go_on_said_back_is_not_asked_too(put_to_her: Put) -> None:
    """Said back to her, "Sorry, carry on." is a reply as well as a go-on:
    cut in on, it is only the go-on."""
    her = await put_to_her(_Playing(60.0, 1.0))
    await her.back("One.")

    await her.hears("cut_in")
    await her.hears("addressed", "go_on")
    await her.answering.said()

    assert not her.answering.waiting
    assert her.call.spoken == [b"One.", b"One."]


async def test_cut_in_on_live_she_is_asked_to_carry_on(put_to_her: Put) -> None:
    """Live, her answer is cut where it was heard to in her call (``stop``),
    and going on is hers: asked to carry on from there."""
    live = FakeLive(spoken=(BILLING,))
    her = await put_to_her(live=live)
    her.call.until = asyncio.get_running_loop().time() + 60
    await her.back(BILLING)

    await her.hears("cut_in")
    assert live.stopped and her.call.silenced
    await her.hears("go_on")
    await her.answering.said()

    assert live.asked == [answers.CARRY_ON]


async def test_cut_in_on_live_while_her_answer_is_still_made(put_to_her: Put) -> None:
    """Live, she is heard as she makes her answer, before its run is back:
    cut in on then, she stops, and what she says going on is posted."""
    live = FakeLive(BILLING)
    her = await put_to_her(live=live)
    her.call.until = asyncio.get_running_loop().time() + 60  # her voice playing

    await her.hears("cut_in")
    await her.back("")  # cut off: nothing came back
    await her.hears("go_on")
    await her.answering.said()

    assert live.stopped and her.call.said == [BILLING]
