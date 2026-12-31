"""What the bot takes from Meet's captions (``bot.transcript``): which are
one line drawn again, which are her own echo, and when each is written, a
line put to her once it is said to its end."""

import asyncio
from collections.abc import Awaitable, Callable

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.bot import transcript as captions
from app.services.meetings.domains.bot.transcript import said_again
from app.services.meetings.domains.moments import detectors
from app.services.meetings.domains.moments.service import moments_of
from app.services.meetings.models import Caption, MomentRecord
from tests._meetings import a_meeting, hold_the_answers


class Ears:
    """What the bot ("Notes") hears of a meeting."""

    def __init__(
        self, db: AsyncSession, monkeypatch: pytest.MonkeyPatch, meeting_id: int
    ) -> None:
        self.db, self.monkeypatch = db, monkeypatch
        self.transcript = captions.Transcript(meeting_id, "Notes")

    def within(self, **seconds: float) -> None:
        """Its waits: ``beat`` (``BEAT_SECONDS``), ``settle``, ``again``,
        ``end``."""
        for name, value in seconds.items():
            self.monkeypatch.setattr(captions, f"{name.upper()}_SECONDS", value)

    def her(self, words: str, until: float) -> None:
        """Her voice says ``words``, played ``until`` seconds from now."""
        ends = asyncio.get_running_loop().time() + until
        self.transcript.her = lambda: (ends, words)

    async def hears(self, *shown: Caption) -> list[str]:
        """The kinds of moment made of the captions ``shown``: those due,
        written."""
        due = self.transcript.take(list(shown))
        made = await self.transcript.write(self.db, due) if due else []
        return [kind for _, kind in made]

    async def moments(self) -> list[MomentRecord]:
        return await moments_of(self.db, self.transcript.meeting_id)


Hearing = Callable[..., Awaitable[Ears]]


@pytest.fixture
def hearing(async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Hearing:
    """A meeting heard: written on every look, a line for the bot too,
    unless the waits say. What is put to her is asked, never run."""
    hold_the_answers(monkeypatch)

    async def ears(**seconds: float) -> Ears:
        heard = Ears(async_db_session, monkeypatch, await a_meeting(async_db_session))
        heard.within(**{"beat": 0.0, "settle": 0.0, **seconds})
        return heard

    return ears


async def test_a_line_for_the_bot_is_written_once_its_speaker_pauses(
    hearing: Hearing,
) -> None:
    """Captions put a question mark on every pause: a line naming the bot,
    or said right after it spoke, waits until it stops changing, then is
    written at once, never on the beat half said."""
    ears = await hearing(settle=60.0)
    whole = Caption("1", "Dana", "Hey Notes, can you tell us how a request gets in?")

    assert await ears.hears(Caption("1", "Dana", "Hey Notes, can you tell us?")) == []
    assert await ears.hears(whole) == []
    assert ears.transcript.held  # the call is looked at quickly meanwhile
    ears.within(settle=0.0)
    assert await ears.hears(whole) == ["addressed"]

    await ears.hears(whole, Caption("2", "You", "Through the gateway."))
    ears.within(settle=60.0)
    back = Caption("3", "Dana", "And then where does it go?")
    assert await ears.hears(back) == []  # said back to it: held too
    await ears.hears(Caption("4", "Sam", "Can we move on to lunch now?"))
    assert "4" not in ears.transcript.pending  # not the one it answered: not held


async def test_a_stop_is_written_the_moment_it_is_heard(hearing: Hearing) -> None:
    """A stop waits on neither the beat nor its speaker's pause: named or
    not, it is written (and stops her) at the next look."""
    ears = await hearing(beat=3600.0, settle=60.0)

    assert await ears.hears(Caption("1", "Dana", "Stop.")) == ["stop"]
    assert await ears.hears(Caption("2", "Dana", "Hey Notes, stop.")) == ["stop"]
    # Stopped, what she is told next is put to her only by name.
    ears.within(settle=0.0)
    await ears.hears(Caption("3", "You", "Then the"))
    after = Caption("4", "Dana", "How does a request reach the database?")
    assert await ears.hears(after) == []


async def test_a_stop_calls_off_what_its_speaker_was_still_asking(
    hearing: Hearing,
) -> None:
    """A stop is written at once, a question only once it settles: the
    question its speaker was still saying ("All open AI questions",
    "Actually, Illiana, stop") was asked after the stop, and answered.
    Called off, it is in the transcript, never asked."""
    ears = await hearing(beat=3600.0, settle=60.0)
    asking = Caption("1", "Dana", "Notes, what are all the open questions?")
    stop = Caption("2", "Dana", "Actually, Notes, stop.")

    await ears.hears(asking)
    assert await ears.hears(asking, stop) == ["stop"]
    ears.within(settle=0.0)

    assert await ears.hears(asking, stop) == []
    assert ears.transcript.hearing() == []
    assert "open questions" in " ".join(ears.transcript.lines.values())


async def test_a_line_begun_over_her_is_written_at_once_and_cuts_in(
    hearing: Hearing,
) -> None:
    """Talking over her waits on neither the beat nor a pause: it is written,
    and cuts in, at the next look. Her echo meanwhile waits as ever."""
    ears = await hearing(beat=3600.0, settle=60.0)
    words = "The deploy failed at four because the cache was cold."
    ears.her(words, until=60)

    echo = Caption("1", "Dana", "because the cache")
    assert await ears.hears(echo) == []
    assert "cut_in" in await ears.hears(echo, Caption("2", "Dana", "Wait, which?"))

    # Once she is quiet, what it grows into waits as ever.
    ears.her(words, until=-captions.CAPTION_LAG - 1)
    grown = Caption("2", "Dana", "Wait, which deploy? The one at four?")
    assert ears.transcript.take([echo, grown]) == []


async def test_a_caption_moving_wakes_her_only_where_it_may_be_for_her(
    hearing: Hearing,
) -> None:
    """The page tells her each caption that moved; she looks at once only
    where it may need her: her name or a stop, more of a line still being
    put to her, the one she is answering while a reply still counts, or
    anyone over her voice. Small talk and her own captions wait for the
    next look."""
    ears = await hearing()

    def wakes(speaker: str, text: str) -> bool:
        return ears.transcript.worth_a_look([Caption("1", speaker, text)])

    assert wakes("Dana", "Hey Notes, who") and wakes("Dana", "Notes, stop.")
    assert not wakes("Sam", "Lunch at noon?") and not wakes("Notes", "Sure, Dana.")

    ears.transcript.held = {"9"}  # Dana's question, still being said
    assert wakes("Sam", "Lunch at noon?")
    ears.transcript.held = set()
    ears.transcript.asker = "Sam"
    ears.her("It ships at four.", until=-60)  # long since
    assert not wakes("Sam", "And after that?")
    ears.her("It ships at four.", until=-3)  # just said
    assert wakes("Sam", "And after that?")
    ears.transcript.asker = ""
    ears.her("The deploy failed.", until=60)  # playing
    assert wakes("Sam", "Wait.")


async def test_a_question_begun_over_her_cuts_in_at_once_and_is_asked_in_full(
    hearing: Hearing,
) -> None:
    """Begun over her, a question cuts in at once but is asked only once it
    is said in full: meeting 63's "Can you tell me?" was answered before
    "if we're using SQLite?" was said."""
    ears = await hearing(beat=3600.0, settle=60.0)
    ears.her("The inventory has fourteen components.", until=60)

    assert await ears.hears(Caption("1", "Dana", "Notes, can you tell me?")) == [
        "cut_in"
    ]
    ears.within(settle=0.0)
    whole = Caption("1", "Dana", "Notes, can you tell me if we use SQLite?")
    assert "addressed" in await ears.hears(whole)


async def test_a_line_captioned_just_after_her_voice_ended_was_begun_over_her(
    hearing: Hearing,
) -> None:
    """A caption shows ``CAPTION_LAG`` after its words: one seen a second
    after her voice ended was begun while she was still heard (meeting 62's
    "Illiana, wait." and "We gotta stop." were taken as said after her)."""
    ears = await hearing(settle=60.0)
    ears.her("There is one task running right now, the meetings queue.", until=-1)

    assert "cut_in" in await ears.hears(Caption("1", "Dana", "Notes, wait."))


ASKED = Caption("1", "Dana", "Hey Notes, which part should I look at?")
CHOICE = "Let me look that up. The scheduler or the worker?"


async def test_her_own_words_heard_back_through_a_mic_are_not_put_to_her(
    hearing: Hearing, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Her speech, picked up by the asker's microphone as she says it, is
    captioned as theirs: words of hers said back while she talks are her
    echo, not asked of her again. The same words said once she is done are
    a reply."""
    ears = await hearing()
    her = Caption("2", "You", CHOICE)
    await ears.hears(ASKED)
    await ears.hears(ASKED, her)

    assert await ears.hears(ASKED, her, Caption("3", "Dana", "Let me.")) == []
    monkeypatch.setattr(detectors, "ECHO_SECONDS", -1.0)  # she is done talking
    reply = Caption("4", "Dana", "The worker?")
    assert await ears.hears(ASKED, her, reply) == ["addressed"]


async def test_her_words_heard_back_while_her_voice_plays_are_her_echo(
    hearing: Hearing,
) -> None:
    """Meet captions her late, or not at all: what she is saying and until
    when is the bot's own (``her``). Her words heard back while it plays
    are her echo; said back once it has played, a reply."""
    ears = await hearing()
    await ears.hears(ASKED)

    ears.her(CHOICE, until=60)
    assert await ears.hears(ASKED, Caption("2", "Dana", "Let me.")) == []
    ears.her(CHOICE, until=-5)
    reply = Caption("3", "Dana", "The worker?")
    assert await ears.hears(ASKED, reply) == ["addressed"]


async def test_her_echo_is_told_by_her_words_as_both_are_captioned(
    hearing: Hearing,
) -> None:
    """Her caption and its echo under the asker's name grow together: the
    echo, first seen at "Yes,", is held until it settles and then told by
    all she has said by then, not by her first word."""
    ears = await hearing()
    asked = Caption("1", "Dana", "Notes, can you hear me?")
    await ears.hears(asked)

    ears.within(settle=60.0)
    grown: list[Caption] = []
    for words in ("Yes,", "Yes, I can", "Yes, I can hear", "Yes, I can hear you."):
        grown = [asked, Caption("2", "You", words), Caption("3", "Dana", words)]
        await ears.hears(*grown)
    ears.within(settle=0.0)

    assert await ears.hears(*grown) == []
    # Her caption growing is kept once, not once a look.
    assert ears.transcript.before["3"][3].count("hear") == 1


@pytest.mark.parametrize(
    ("begun", "after", "named", "asked"),
    [
        (0.0, 3.0, "Nodes", 1),  # a second block, a moment after the first
        # Begun long before, but said until now: a long question, drawn
        # again whole as its speaker finished, was answered twice.
        (10.0, 3.0, "Nodes", 1),
        (0.0, -1.0, "Notes", 2),  # a while later: asked again
    ],
)
async def test_a_question_put_to_her_again_at_once_is_asked_once(
    hearing: Hearing,
    monkeypatch: pytest.MonkeyPatch,
    begun: float,
    after: float,
    named: str,
    asked: int,
) -> None:
    """Meet at times draws one question twice, her name spelled anew, in a
    way the caption check misses (``_drawn_again``): the same speaker
    putting the same to her within ``AGAIN_SECONDS`` is that line again,
    written over it and asked once."""
    monkeypatch.setattr(captions.Transcript, "_drawn_again", lambda *a: None)
    ears = await hearing()
    first = Caption("1", "Dana", "Notes, do you have access to all our meetings?")
    again = Caption("2", "Dana", first.text.replace("Notes", named))

    made = await ears.hears(first)
    ears.transcript.first_seen["1"] -= begun
    ears.within(again=after)
    made += await ears.hears(first, again)

    assert made == ["addressed"] * asked
    assert len(set(ears.transcript.rows.values())) == asked
    assert len(await ears.moments()) == asked


async def test_a_line_for_her_is_heard_before_it_is_said_in_full(
    hearing: Hearing,
) -> None:
    """While a line for her is still being said (held until its speaker
    pauses), it is already hers to show: who is saying it, and what of it
    so far."""
    ears = await hearing(settle=60.0)

    await ears.hears(Caption("1", "Dana", "Hey Notes, who"))
    await ears.hears(Caption("1", "Dana", "Hey Notes, who owns it?"))

    assert ears.transcript.hearing() == [("Dana", "Hey Notes, who owns it?")]


async def test_a_line_for_her_paused_before_its_end_is_still_hers(
    hearing: Hearing,
) -> None:
    """Meet ends a line (its full stop, its question mark) a few seconds
    after its speaker pauses. Written at the pause, it asked her nothing
    (a line is put to her once said to its end), her card fell back to
    Listening, and came back to the question once Meet ended it: held until
    it ends, it is heard throughout, and asked once."""
    ears = await hearing()

    assert await ears.hears(Caption("1", "Dana", "Hey Notes, who owns it")) == []
    assert ears.transcript.hearing() == [("Dana", "Hey Notes, who owns it")]
    ended = Caption("1", "Dana", "Hey Notes, who owns it?")
    assert await ears.hears(ended) == ["addressed"]


async def test_a_line_for_her_meet_never_ends_is_given_up_on(hearing: Hearing) -> None:
    """One Meet never puts a full stop to is written after ``END_SECONDS``,
    not held (and shown on her card) for the rest of the call."""
    ears = await hearing()
    unended = Caption("1", "Dana", "Hey Notes, who owns it")
    assert ears.transcript.take([unended]) == []

    ears.within(end=0.0)

    assert [due.text for due in ears.transcript.take([unended])] == [unended.text]
    assert ears.transcript.hearing() == []


async def test_each_time_the_bot_is_named_in_one_long_caption_is_its_own_line(
    hearing: Hearing,
) -> None:
    """Meet keeps one caption while a speaker talks on: it is cut before each
    sentence naming the bot, so each question put to it is heard."""
    ears = await hearing()
    talk = "What can you tell me? Hey Notes. How is billing going right now?"

    assert await ears.hears(Caption("1", "Dana", talk)) == ["addressed"]
    more = Caption("1", "Dana", f"{talk} Hey Notes, who owns the invoices?")
    assert await ears.hears(more) == ["addressed"]

    first, then = await ears.moments()
    assert first.line_id != then.line_id


async def test_a_caption_meet_draws_again_is_the_same_line(hearing: Hearing) -> None:
    """Meet sometimes starts a second block for what a speaker is still
    saying (the name spelled anew, the rest run on): it is that line drawn
    again, asked once, never two questions."""
    ears = await hearing()
    first = Caption("1", "Dana", "Notes, can you tell me how a?")
    begun = Caption("2", "Dana", "Nodes.")  # too little yet to tell
    again = Caption("2", "Dana", "Nodes, can you tell me how a? Uh, a request gets in.")

    made = await ears.hears(first)
    for second in (begun, again, again):
        made += await ears.hears(first, second)

    assert made == ["addressed"]
    (moment,) = await ears.moments()
    assert moment.text.endswith("a request gets in.")


async def test_captions_meet_draws_again_whole_are_the_lines_they_were(
    hearing: Hearing,
) -> None:
    """Scrolling or laying out again, Meet puts new blocks in place of the
    ones it showed, long after they were said: each is the line it was,
    asked once, and nobody has spoken again."""
    ears = await hearing(again=-1.0)  # said a while ago
    shown = [
        ("Sam", "The invoices went out late."),
        ("Dana", "Notes, who owns billing?"),
        ("Sam", "The invoices went out late."),  # said twice: two lines
    ]

    made, drawn = [], []
    for look in range(8):
        drawn = [Caption(f"{look}-{n}", *line) for n, line in enumerate(shown)]
        made += await ears.hears(*drawn)
    said_on = Caption("9-1", "Dana", "Notes, who owns billing? It was Sam.")
    made += await ears.hears(drawn[0], said_on, drawn[2])

    assert made == ["addressed"]
    assert len(ears.transcript.rows) == 3
    assert len(ears.transcript.spoke) == 4  # three lines said, one said on
    (moment,) = await ears.moments()
    assert moment.text.endswith("It was Sam.")


async def test_a_caption_drawn_again_is_the_longest_line_it_could_be(
    hearing: Hearing,
) -> None:
    """Her name said alone, then a question: drawn again, the question is
    the question, not the name said on."""
    ears = await hearing(again=-1.0)
    question = "Notes. Who owns billing?"
    await ears.hears(Caption("1", "Dana", "Notes."), Caption("2", "Dana", question))

    assert ears.transcript.take([Caption("3", "Dana", question)]) == []


async def test_a_block_drawn_again_twice_over_is_still_heard(hearing: Hearing) -> None:
    """Begun again in a second block, then both put in one: what is said on
    in that one is heard."""
    ears = await hearing()
    first = Caption("a", "Dana", "Notes, who owns")
    await ears.hears(first)
    await ears.hears(first, Caption("b", "Dana", "Notes, who owns bill"))

    whole = "Notes, who owns billing? And payroll?"
    (due,) = ears.transcript.take([Caption("c", "Dana", whole)])

    assert due.text == whole


async def test_the_same_words_said_again_below_what_is_shown_are_a_new_line(
    hearing: Hearing,
) -> None:
    """Her first stop scrolls off as the second is said: it is a stop."""
    ears = await hearing(again=-1.0)
    stop, talk = "Notes, stop.", Caption("2", "Sam", "Right, so.")
    await ears.hears(Caption("1", "Dana", stop), talk)

    (due,) = ears.transcript.take([talk, Caption("3", "Dana", stop)])

    assert (due.line, due.text) == ("3", stop)


async def test_a_question_drawn_again_word_by_word_is_not_put_to_her_again(
    hearing: Hearing,
) -> None:
    """Drawn again from its first words, a question ends as it was already
    written: there is nothing new to write, or to hear."""
    ears = await hearing()
    said = "Notes, who owns billing?"
    await ears.hears(Caption("1", "Dana", said))

    for block in ("1", "2"):  # in its own block, then in a new one
        for text in ("Notes, who", said):
            assert ears.transcript.take([Caption(block, "Dana", text)]) == []

    assert ears.transcript.hearing() == []


@pytest.mark.parametrize(
    ("before", "shown", "again"),
    [
        (  # the name spelled anew
            "Illiana, how many workers are there?",
            "Ileana. How many workers are there?",
            True,
        ),
        (  # the rest of it run on
            "Illiana, can you tell me how a?",
            "Iliana, can you tell me how a? Uh, request gets to the database.",
            True,
        ),
        (  # drawn again with the name spelled anew in its first words
            "So Illiana, um, if redis goes down?",
            "So Ileana, um,",
            True,
        ),
        (  # drawn again from mid-way
            "Yeah, I don't know, Illiana said. It was fine earlier, though.",
            "Ileana said it was fine earlier.",
            True,
        ),
        (
            "Iliana, can you tell me how a? Uh, request gets to the database.",
            "Yeah, how does a request get to the database?",
            False,
        ),
        (
            "Hey Illiana, how is it going?",
            "Hey Illiana, how many workers are there?",
            False,
        ),
    ],
)
def test_a_block_is_the_last_drawn_again_only_where_it_says_it_again(
    before: str, shown: str, again: bool
) -> None:
    assert said_again(before, shown) is again
