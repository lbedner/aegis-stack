"""Moments: what is heard in a call that something can be done with. A
detector per kind reads each line as the bot writes it, and again as it
grows; the first kind is a question someone other than the owner asks."""

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.moments import detectors
from app.services.meetings.domains.moments.detectors import Heard, register_detector
from app.services.meetings.domains.moments.queries import before_in
from app.services.meetings.domains.moments.service import (
    find_again,
    moments_of,
    state_of,
)
from app.services.meetings.domains.moments.tidy import meeting_ids_of
from app.services.meetings.domains.notes.queries import delete_in
from app.services.meetings.models import Caption, MeetingMoment, TranscriptLine
from app.services.meetings.service import MeetingsService, write_captions
from tests._meetings import (
    MEET,
    a_meeting,
    a_run,
    hold_the_answers,
    kept_series,
    said,
    someone_else,
    topic,
)
from tests._session import rows_of


async def test_a_question_someone_asks_is_a_moment(
    async_db_session: AsyncSession,
) -> None:
    meeting_id = await a_meeting(async_db_session)

    lines = await said(
        async_db_session,
        meeting_id,
        ("Dana", "The report is late."),
        ("Dana", "Can we ship the CSV export this week?"),
    )

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert moment.kind == "question"
    assert moment.line_id == lines[1]
    assert moment.speaker == "Dana"
    assert moment.text == "Can we ship the CSV export this week?"


async def test_the_owners_own_question_is_not(async_db_session: AsyncSession) -> None:
    meeting_id = await a_meeting(async_db_session)
    await said(async_db_session, meeting_id, ("Sam", "Hi."))
    await MeetingsService(async_db_session, None).set_me(meeting_id, "Sam")

    await said(async_db_session, meeting_id, ("Sam", "Is everyone here?"))

    assert await moments_of(async_db_session, meeting_id) == []


async def test_a_line_that_grows_into_a_question_becomes_one_and_follows_it(
    async_db_session: AsyncSession,
) -> None:
    """A caption keeps growing while its speaker talks: the moment appears
    when the line turns into a question, and its text follows the line."""
    meeting_id = await a_meeting(async_db_session)
    rows: dict[str, int] = {}

    async def caption(text: str, at: float) -> None:
        line = Caption("1", "Dana", text)
        await write_captions(async_db_session, meeting_id, [line], rows, at, {"1": 0.0})

    await caption("So the export", 1.0)
    assert await moments_of(async_db_session, meeting_id) == []
    await caption("So the export, can it ship?", 2.0)
    await caption("So the export, can it ship this week?", 3.0)

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert moment.text == "So the export, can it ship this week?"


async def test_a_detector_registered_for_a_kind_finds_its_moments(
    async_db_session: AsyncSession,
) -> None:
    """Moments are not only questions: any kind a detector is registered
    for is found the same way."""
    register_detector(
        "mention",
        lambda heard: heard.text if "GridCo" in heard.text else None,
        replace=True,
    )
    try:
        meeting_id = await a_meeting(async_db_session)
        await said(async_db_session, meeting_id, ("Tom", "GridCo moves to OAuth."))

        (moment,) = await moments_of(async_db_session, meeting_id)
        assert (moment.kind, moment.text) == ("mention", "GridCo moves to OAuth.")
    finally:
        detectors.unregister_detector("mention")


async def test_questions_asked_close_together_are_one(
    async_db_session: AsyncSession,
) -> None:
    """A burst of questions on one thing (a question, its follow-up, a
    fragment) is one: led by the first, the rest with it, and a prompt
    that has them all; a question asked minutes later is its own."""
    meeting_id = await a_meeting(async_db_session)
    first, _, follow, later = await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Tom", "It depends on billing."),
        ("Dana", "Did billing sign off on it?"),
        ("Priya", "How long has delivery taken?"),
        at=[0.0, 20.0, 40.0, 400.0],
    )

    led, alone = await moments_of(async_db_session, meeting_id)

    assert (led.line_id, [m.line_id for m in led.also]) == (first, [follow])
    assert (alone.line_id, alone.also) == (later, [])
    copy = next(a for a in led.actions if a.where == "browser")
    assert "export ship" in (copy.prompt or "") and "billing sign off" in (
        copy.prompt or ""
    )
    assert "It depends on billing." in (copy.prompt or "")


async def test_questions_on_one_topic_are_one_card_wherever_said(
    async_db_session: AsyncSession,
) -> None:
    """Once questions carry a topic (the model's clean-up), one topic is one
    card, however far apart in the call they were asked, under its topic."""
    meeting_id = await a_meeting(async_db_session)
    early, late = await said(
        async_db_session,
        meeting_id,
        ("Dana", "How do members return a scale?"),
        ("Tom", "What does the assistant say about returns?"),
        apart=900.0,
    )
    found = await moments_of(async_db_session, meeting_id)
    await topic(async_db_session, [m.id for m in found], "Scale returns")

    (card,) = await moments_of(async_db_session, meeting_id)

    assert card.topic == "Scale returns"
    assert (card.line_id, [m.line_id for m in card.also]) == (early, [late])


async def test_past_meetings_are_looked_over_again(
    async_db_session: AsyncSession,
) -> None:
    """A meeting kept before a detector (or before it changed) is read
    again: a question it now finds is made, and one it no longer finds goes,
    unless something was already asked of it."""
    meeting_id = await a_meeting(async_db_session)
    real, noise, asked = await said(
        async_db_session,
        meeting_id,
        ("Dana", "Can the export ship this week?"),
        ("Tom", "Right?"),
        ("Tom", "Okay?"),
    )
    await delete_in(async_db_session, MeetingMoment.meeting_id, [meeting_id])
    # As a looser detector once kept them: the noise, and one asked of.
    stale = MeetingMoment(
        meeting_id=meeting_id, line_id=noise, kind="question", text="Right?"
    )
    kept = MeetingMoment(
        meeting_id=meeting_id, line_id=asked, kind="question", text="Okay?"
    )
    async_db_session.add_all([stale, kept])
    await async_db_session.flush()
    async_db_session.add(a_run(kept.id or 0, action="agent", prompt="?"))
    await async_db_session.commit()

    await find_again(async_db_session, [meeting_id])

    found = await moments_of(async_db_session, meeting_id)
    lines = [m.line_id for led in found for m in [led, *led.also]]
    assert sorted(lines) == sorted([real, asked])


async def test_what_the_bot_obeyed_is_not_read_over(
    async_db_session: AsyncSession,
) -> None:
    """A cut-in, a go-on and a stop are the call's, read as it heard them
    (her voice, played): read over from the lines kept, none is dropped."""
    meeting_id = await a_meeting(async_db_session)
    (line,) = await said(async_db_session, meeting_id, ("Dana", "Hold on there."))
    async_db_session.add(
        MeetingMoment(
            meeting_id=meeting_id, line_id=line, kind="cut_in", text="Hold on there."
        )
    )
    await async_db_session.commit()

    await find_again(async_db_session, [meeting_id])

    kinds = await async_db_session.exec(
        select(MeetingMoment.kind).where(MeetingMoment.line_id == line)
    )
    assert "cut_in" in kinds.all()


async def test_a_call_still_going_is_not_read_over(
    async_db_session: AsyncSession,
) -> None:
    """While the bot is in, its moments are its own to keep: looking the
    call over then would drop what it is still adding."""
    from app.services.meetings.domains.moments.tidy import look_over
    from app.services.meetings.models import MeetingStatus
    from app.services.meetings.service import NOT_DONE, transition

    meeting_id = await a_meeting(async_db_session)
    (noise,) = await said(async_db_session, meeting_id, ("Tom", "Right?"))
    await transition(
        async_db_session, meeting_id, MeetingStatus.IN_CALL, from_=NOT_DONE
    )
    async_db_session.add(
        MeetingMoment(
            meeting_id=meeting_id, line_id=noise, kind="question", text="Right?"
        )
    )
    await async_db_session.commit()

    await look_over(async_db_session, [meeting_id])

    (kept,) = await moments_of(async_db_session, meeting_id)
    assert kept.line_id == noise


async def test_a_series_or_every_meeting_is_read_over(
    async_db_session: AsyncSession,
) -> None:
    """What ``find_again`` is handed for a series: its meetings, every one
    on its link however it was pasted; or every meeting."""
    svc = MeetingsService(async_db_session, None)
    first = await svc.request(MEET, "Notes")
    again = await svc.request(f"{MEET}?authuser=0", "Notes")
    elsewhere = await svc.request("https://meet.google.com/zzz-zzzz-zzz", "Notes")
    theirs = await MeetingsService(
        async_db_session, await someone_else(async_db_session)
    ).request(MEET, "Notes")
    series_id = await kept_series(async_db_session, None)

    on_it = await meeting_ids_of(async_db_session, series_id)
    every = await meeting_ids_of(async_db_session)

    # A series is its owner's: another owner's meeting on the link is not in it.
    assert sorted(on_it) == sorted([first.id, again.id])
    assert sorted(every) == sorted([first.id, again.id, elsewhere.id, theirs.id])
    with pytest.raises(LookupError):
        await meeting_ids_of(async_db_session, 0)


def test_what_a_detector_reads() -> None:
    """A detector sees one line: who said it, whether that is the owner,
    and what was said so far."""
    heard = Heard(line_id=1, speaker="Dana", text="Is it ready?", is_me=False)

    assert detectors.question(heard) == "Is it ready?"
    assert detectors.question(Heard(1, "Sam", "Is it ready?", is_me=True)) is None
    assert detectors.question(Heard(1, "Dana", "It is ready.", is_me=False)) is None


@pytest.mark.parametrize(
    "said",
    [
        "Did that ship?",
        "We're not shipping the trackers, right?",
        "The rollout slipped. How long has delivery taken on average?",
        "We could ask them on sign-up, what do they wear?",
        "Thank you. How long has delivery taken?",
        "So, you know, how does the export work?",
        "What is the assistant saying when they ask for a return?",
    ],
)
def test_a_question_is_asked_as_one(said: str) -> None:
    """The last sentence asks: it opens on a question word or an auxiliary
    (a clause of it may), or it ends on a tag (``..., right?``)."""
    assert detectors.question(Heard(1, "Dana", said, is_me=False)) == said


@pytest.mark.parametrize(
    "said",
    [
        "Right?",
        "Correct?",
        "So, so?",
        "Okay, um?",
        "Also okay?",
        "Catch okay?",
        "No, no, no, no?",
        "Doesn't change much. Okay?",
        "And from the warehouse, okay?",
        "Oh, okay. Got you understood it?",
    ],
)
def test_a_rising_tone_is_not_a_question(said: str) -> None:
    """Captions end anything said with a rising tone in a question mark:
    a filler, a yes or no, or a statement that trails off is not asked."""
    assert detectors.question(Heard(1, "Dana", said, is_me=False)) is None


PEOPLE = frozenset({"Dana Okafor", "Tom Becker", "Priya Shah"})


@pytest.mark.parametrize(
    "said",
    [
        "Is Priya to check on? Or let Tom how many trackers have we sent out, "
        "and how many have actually, uh? Have been giving readings back?",
        "Okay, okay. Do you think that we need?",
        "Tom, can you send that over?",
        "Okay, so um, can, can you send Priya the login?",
        "So, when you say billing, is it the yearly plan?",
        "Wait, what do you mean by that?",
        "Uh, can I say something?",
        "Is that correct Tom?",
    ],
)
def test_a_question_asked_of_someone_in_the_call_is_theirs(said: str) -> None:
    """Asked of a person (by name, or as *you*), or asking leave: theirs to
    answer, not an agent's."""
    heard = Heard(1, "Dana Okafor", said, is_me=False, people=PEOPLE)
    assert detectors.question(heard) is None


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        (
            "Hey Illiana, what did we decide about the launch?",
            "what did we decide about the launch?",
        ),
        (
            "Eliana, can you check what the worker is doing?",
            "can you check what the worker is doing?",
        ),
        ("Hey illiana. How you doing?", "How you doing?"),
        ("Hey Illiana, how's it going?", "how's it going?"),
        (  # captioned as asked, though it opens on no question word
            "So Illiana, um, if redis goes down? Uh, what happens?",
            "um, if redis goes down? Uh, what happens?",
        ),
        (
            "So Iliana tell me who owns the billing service.",
            "tell me who owns the billing service.",
        ),
        (
            "What would break if Redis went down, Illiana?",
            "What would break if Redis went down?",
        ),
        (  # talking on past the question, in the same line
            "Illiana, what are you all about? She wasn't gonna get that.",
            "what are you all about? She wasn't gonna get that.",
        ),
        ("Hey Illiana is Redis up?", "is Redis up?"),  # a greeting: to her
        (  # a pause captioned as a question mark mid-question
            "Ileana, can you tell me how? Request gets from the traffic layer.",
            "can you tell me how? Request gets from the traffic layer.",
        ),
        (  # asked by its tone, captioned as said (meeting 63)
            "Illiana, you can't list the components and services.",
            "you can't list the components and services.",
        ),
        ("Good morning, Illiana.", "Good morning."),  # greeted: she greets back
    ],
)
def test_a_line_put_to_the_bot_by_name_wakes_it(said: str, asked: str) -> None:
    """Captions spell her as they hear her (Iliana, Eliana): a line that
    opens on her name, after a greeting at most, or closes on it, is put to
    her, asked or not (a tone asks what captions write as said); what she
    is asked is the rest of it."""
    heard = Heard(1, "Dana", said, is_me=False, addressee="Illiana")

    assert detectors.addressed(heard) == asked


@pytest.mark.parametrize(
    "said",
    [
        "I know he built Iliana to listen to the calls.",  # about her
        "Right or actually is Eliana on here?",  # about her
        "Hey Illiana, what did",  # not said to its end yet
        # her name who the line is about, said to someone else
        "So, so Iliana is actually, uh, going to this website and the one good"
        " thing about Google meet is that all of this?",
        "And Illiana has the logs open, right?",
    ],
)
def test_a_line_about_the_bot_or_asking_nothing_does_not(said: str) -> None:
    heard = Heard(1, "Dana", said, is_me=False, addressee="Illiana")

    assert detectors.addressed(heard) is None


def test_a_number_or_another_alphabet_said_back_is_something_said() -> None:
    def back(text: str) -> str | None:
        return detectors.addressed(
            Heard(1, "Dana", text, False, addressee="Illiana", replying=True)
        )

    assert [back(said) for said in ("42.", "\u0414\u0430.")] == ["42.", "\u0414\u0430."]


def test_only_a_speaker_who_may_wake_the_bot_does() -> None:
    """``addressee`` is the bot's name only where that speaker may wake it
    (anyone, or only the owner: its agent's setting) and is not the bot."""
    heard = Heard(1, "Dana", "Hey Illiana, who owns billing?", is_me=False)

    assert detectors.addressed(heard) is None


def test_a_line_said_back_to_the_bot_is_put_to_it_without_its_name() -> None:
    """Right after it spoke, a reply needs no "Hey Illiana" again: what
    is said back (asked or not) is put to it."""
    asked = "Can you tell us how a request reaches the database?"
    told = "The one from the traffic layer."

    def back(
        text: str, replying: bool = True, addressee: str = "Illiana"
    ) -> str | None:
        people = frozenset({"Dana", "Lawrence Casely-Hayford"})
        return detectors.addressed(
            Heard(1, "Dana", text, False, people, addressee, replying=replying)
        )

    assert back(asked) == asked and back(told) == told
    assert back(asked, replying=False) is None
    assert back(asked, addressee="") is None  # one who may not wake it
    assert back("Okay.") is None  # a sound, not a reply
    assert back("And the database.") == "And the database."  # short, still asks
    assert back("Thank you.") is None and back("Got it, thanks!") is None
    # Said to another in the call (by name), or about it (*she*): not back.
    assert back("Were you able to hear that Lawrence?") is None
    assert back("No, she's only supposed to listen to me.") is None


@pytest.mark.parametrize(
    "said",
    [
        "Hey Illiana, stop.",
        "Stop.",
        "Illiana, be quiet.",
        "Okay, that's enough.",
        "Stop, stop, stop.",
        "Shut up, Illiana.",
        "Never mind",
        "Illiana stop talking",
        "No, no. Stop.",
        "Actually, Eliana stop.",  # what is said to her by name
        "Ileana stop! I.",  # grown past the stop
        "Illiana, um, stop. We should go.",
    ],
)
def test_one_who_may_wake_the_bot_stops_it(said: str) -> None:
    """A stop, said by itself (her name and a greeting at most beside it),
    stops her: at once, not waiting for the caption to end, and it is
    never a question put to her."""
    heard = Heard(1, "Leonard", said, True, addressee="Illiana", replying=True)

    assert detectors.stop(heard) == said
    assert detectors.addressed(heard) is None


def test_a_stop_counts_only_from_one_who_may_wake_the_bot_and_alone() -> None:
    def stop(text: str, addressee: str = "Illiana") -> str | None:
        return detectors.stop(Heard(1, "Leonard", text, True, addressee=addressee))

    assert stop("Stop.", addressee="") is None  # one who may not wake her
    assert stop("Stop the deploy and tell me why it failed.") is None
    assert stop("We should stop for lunch.") is None
    assert stop("We should stop for lunch, Illiana.") is None


def test_a_line_begun_while_she_talks_is_over_her_unless_it_is_her_echo() -> None:
    """``Before`` says how long before a line began she was last heard: below
    zero, her voice was still playing. Her own words heard back meanwhile
    are her echo, not someone over her."""
    words = "The deploy failed at four because the cache was cold."

    def over(text: str, gap: float = -2.0, speaker: str = "Leonard") -> bool:
        before = ("You", gap, "Leonard", words)
        return detectors.talking_over(before, speaker, "Illiana", text)

    assert over("Wait, which deploy?")
    assert not over("because the cache")  # her echo
    assert not over("Wait, which deploy?", gap=0.5)  # she was done
    assert not over("Wait, which deploy?", speaker="Illiana")
    # Read back after the call, the line before is anyone's: two people
    # talking over each other is not someone talking over her.
    dana = ("Dana", -2.0, "Leonard", "The deploy is late.")
    assert not detectors.talking_over(dana, "Leonard", "Illiana", "Wait, which?")
    assert not detectors.talking_over(None, "Leonard", "Illiana", "Wait.")


@pytest.mark.parametrize(
    "said", ["Wait.", "Hold on, which deploy?", "Sorry, can I jump in?"]
)
def test_one_who_may_wake_her_talking_over_her_cuts_in(said: str) -> None:
    heard = Heard(1, "Leonard", said, True, addressee="Illiana", over=True)

    assert detectors.cut_in(heard) == said


def test_said_back_over_her_only_a_real_ask_is_put_to_her() -> None:
    """Her asker talking over her is said back to her (``replying``), but
    "Hold on." is a cut-in, not a question to answer next."""

    def back(text: str) -> str | None:
        return detectors.addressed(
            Heard(
                1, "Leonard", text, True, addressee="Illiana", replying=True, over=True
            )
        )

    assert back("Hold on.") is None
    assert back("Wait, which deploy?") == "Wait, which deploy?"


def test_a_nod_a_stop_or_one_who_may_not_wake_her_is_no_cut_in() -> None:
    def cut(text: str, over: bool = True, addressee: str = "Illiana") -> str | None:
        return detectors.cut_in(
            Heard(1, "Leonard", text, True, addressee=addressee, over=over)
        )

    assert cut("Yeah, right.") is None and cut("Mm-hmm.") is None  # a nod
    assert cut("Thanks, Illiana.") is None and cut("Erm.") is None
    assert cut("Stop.") is None  # a stop's own
    assert cut("Hold on.", over=False) is None
    assert cut("Hold on.", addressee="") is None


@pytest.mark.parametrize(
    "said", ["Go ahead, Illiana.", "Okay Illiana, carry on.", "Illiana, go on."]
)
def test_a_line_put_to_her_that_asks_nothing_tells_her_to_go_on(said: str) -> None:
    """Put to her, it says only a go-on (``GO_ONS``), as a stop says only a
    stop. Whether she has anything to go on with is hers: with nothing, it
    is put to her as any line is."""
    heard = Heard(1, "Leonard", said, True, addressee="Illiana")

    assert detectors.go_on(heard) == said
    assert detectors.addressed(heard) is not None


def test_a_question_a_stop_thanks_or_another_named_is_no_go_on() -> None:
    def go(text: str, replying: bool = False, addressee: str = "Illiana") -> str | None:
        people = frozenset({"Leonard", "Dana"})
        return detectors.go_on(
            Heard(1, "Leonard", text, True, people, addressee, replying=replying)
        )

    assert go("Illiana, what failed?") is None
    assert go("Illiana, stop.") is None and go("Thanks, Illiana.") is None
    assert go("Go ahead, Illiana.", addressee="") is None
    assert go("Go ahead.") is None  # to anyone
    assert go("Sorry, you were saying.", replying=True) == "Sorry, you were saying."
    assert go("Go ahead, Dana.", replying=True) is None  # to another
    # Told to do something, cut in on or not, is asked, never gone on past.
    assert go("Illiana set the owner to. Leonard bedner.") is None
    assert go("Illiana, go ahead and close the ticket.") is None
    # Said over her, it holds her: a cut-in, never also a go-on.
    over = Heard(
        1, "Leonard", "Illiana, hold on.", True, addressee="Illiana", over=True
    )
    assert detectors.go_on(over) is None


@pytest.fixture
def her_answer_held(monkeypatch: pytest.MonkeyPatch) -> None:
    hold_the_answers(monkeypatch)


async def test_a_line_put_to_the_bot_is_its_moment_not_a_question(
    async_db_session: AsyncSession, her_answer_held: None
) -> None:
    meeting_id = await a_meeting(async_db_session)  # the bot joins as "Notes"

    await said(async_db_session, meeting_id, ("Dana", "Hey Notes, who owns billing?"))

    (moment,) = await moments_of(async_db_session, meeting_id)
    assert (moment.kind, moment.text) == ("addressed", "who owns billing?")


async def test_an_agent_that_answers_only_its_owner_is_woken_only_by_them(
    async_db_session: AsyncSession, her_answer_held: None
) -> None:
    from app.services.meetings.models import BotAccount

    agent = BotAccount(name="work", display_name="Notes", login_secret="X")
    async_db_session.add(agent)
    await async_db_session.commit()
    meeting = await MeetingsService(async_db_session, None).request(
        MEET, "Notes", account_id=agent.id
    )
    meeting_id = meeting.id or 0
    await said(async_db_session, meeting_id, ("Sam", "Hi."))
    await MeetingsService(async_db_session, None).set_me(meeting_id, "Sam")

    await said(async_db_session, meeting_id, ("Dana", "Hey Notes, who owns billing?"))
    await said(async_db_session, meeting_id, ("Sam", "Hey Notes, who owns search?"))

    kinds = [(m.kind, m.text) for m in await moments_of(async_db_session, meeting_id)]
    assert ("addressed", "who owns search?") in kinds
    assert ("addressed", "who owns billing?") not in kinds


async def test_each_question_put_to_the_bot_is_its_own_card(
    async_db_session: AsyncSession, her_answer_held: None
) -> None:
    """Questions asked close together are one card; questions put to her by
    name are each answered."""
    from app.services.meetings.domains.moments.service import cards_of

    meeting_id = await a_meeting(async_db_session)
    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, who owns billing?"),
        ("Dana", "Hey Notes, who owns search?"),
    )

    cards = await cards_of(async_db_session, meeting_id)
    assert len({id(card) for card in cards.values()}) == 2


async def test_what_its_asker_says_right_after_the_bot_is_put_to_it(
    async_db_session: AsyncSession, her_answer_held: None
) -> None:
    """Only from the one it answered: someone else talking just after it
    is not talking to it."""
    meeting_id = await a_meeting(async_db_session)

    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, how does a request get in?"),
        ("You", "Could you finish the question?"),
        ("Dana", "How does a request reach the database?"),
        ("You", "Through the gateway, then the API."),
        ("Sam", "Can we move on to lunch now?"),
        apart=2.0,
    )

    kinds = [(m.kind, m.text) for m in await moments_of(async_db_session, meeting_id)]
    assert ("addressed", "How does a request reach the database?") in kinds
    assert ("addressed", "Can we move on to lunch now?") not in kinds


async def test_after_a_stop_what_its_asker_says_next_is_not_put_to_it(
    async_db_session: AsyncSession, her_answer_held: None
) -> None:
    """Stopped, she listens again: only her name wakes her, not the window
    after her last words. A stop is no moment of the meeting to list."""
    meeting_id = await a_meeting(async_db_session)

    await said(
        async_db_session,
        meeting_id,
        ("Dana", "Hey Notes, how does a request get in?"),
        ("You", "Through the gateway, then the API."),
        ("Dana", "Stop."),
        ("You", "Then the"),
        ("Dana", "How does a request reach the database?"),
        apart=2.0,
    )

    kinds = [m.kind for m in await moments_of(async_db_session, meeting_id)]
    assert kinds == ["addressed", "question"]  # the room's question, not hers


async def test_a_line_knows_who_spoke_before_it_and_how_long_ago(
    async_db_session: AsyncSession,
) -> None:
    """Below zero is talking over them. Who last put something to the bot
    is kept until somebody stops it."""
    meeting_id = await a_meeting(async_db_session)
    lines = await said(
        async_db_session,
        meeting_id,
        *(("Dana", "One."), ("Sam", "Two."), ("Dana", "Three."), ("Sam", "Four.")),
        at=(0, 10, 14, 20),
    )
    ends = dict(zip(lines, (4, 15, 16, 21), strict=True))
    for row in await rows_of(async_db_session, TranscriptLine):
        row.end_seconds = ends[row.id]
    for line, kind in ((lines[0], "addressed"), (lines[2], "stop")):
        async_db_session.add(
            MeetingMoment(meeting_id=meeting_id, line_id=line, kind=kind, text="-")
        )
    await async_db_session.flush()

    before = await before_in(async_db_session, [meeting_id])

    assert before == {
        lines[1]: ("Dana", 6.0, "Dana", "One."),
        lines[2]: ("Sam", -1.0, "Dana", "Two."),
        lines[3]: ("Dana", 4.0, "", "Three."),
    }


@pytest.mark.parametrize(
    ("status", "where", "runner", "stalled", "says"),
    [
        ("asked", "app", None, False, "Asked"),
        ("asked", "runner", None, False, "Waiting for a runner"),
        ("asked", "runner", None, True, "No runner is running"),
        ("claimed", "runner", "laptop", False, "Answering on laptop"),
        ("claimed", "app", "app", False, "Answering"),
        ("done", "runner", "laptop", False, "Answered on laptop"),
        ("failed", "runner", None, False, "Answered"),
    ],
)
def test_where_a_run_stands_is_said_with_its_runner(
    status: str, where: str, runner: str | None, stalled: bool, says: str
) -> None:
    said = state_of(status, where, runner, stalled, "Answered")

    assert said.removesuffix("\u2026").split(":")[0] == says
