"""The detectors (``domains.moments.detectors``): what one line of a call is,
from who said it, what was said so far and what the bot was doing then."""

from collections.abc import Callable
from typing import Any

import pytest

from app.services.meetings.domains.moments import detectors
from app.services.meetings.domains.moments.detectors import Heard

PEOPLE = frozenset({"Dana Okafor", "Tom Becker", "Priya Shah"})
WAKES: dict[str, Any] = {"addressee": "Illiana"}  # one who may wake her
REPLYING = WAKES | {"replying": True, "people": PEOPLE}
OVER = WAKES | {"over": True}


def heard(text: str, **how: Any) -> Heard:
    """``text`` as Dana says it, someone other than the owner."""
    return Heard(
        **{"line_id": 1, "speaker": "Dana Okafor", "is_me": False, **how}, text=text
    )


STOPS = (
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
)

# (detector, how it is heard, whether it finds the line, what it is, lines)
ONES = [
    # The last sentence asks: it opens on a question word or an auxiliary (a
    # clause of it may), or it ends on a tag (``..., right?``).
    (
        detectors.question,
        {},
        True,
        "a question",
        "Is it ready?",
        "Did that ship?",
        "We're not shipping the trackers, right?",
        "The rollout slipped. How long has delivery taken on average?",
        "We could ask them on sign-up, what do they wear?",
        "Thank you. How long has delivery taken?",
        "So, you know, how does the export work?",
        "What is the assistant saying when they ask for a return?",
    ),
    (detectors.question, {"is_me": True}, False, "the owner's own", "Is it ready?"),
    # Captions end anything said with a rising tone in a question mark: a
    # filler, a yes or no, or a statement that trails off is not asked.
    (
        detectors.question,
        {},
        False,
        "no question",
        "It is ready.",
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
    ),
    # Asked of a person (by name, or as *you*), or asking leave: theirs to
    # answer, not an agent's.
    (
        detectors.question,
        {"people": PEOPLE},
        False,
        "asked of someone",
        "Is Priya to check on? Or let Tom how many trackers have we sent out, "
        "and how many have actually, uh? Have been giving readings back?",
        "Okay, okay. Do you think that we need?",
        "Tom, can you send that over?",
        "Okay, so um, can, can you send Priya the login?",
        "So, when you say billing, is it the yearly plan?",
        "Wait, what do you mean by that?",
        "Uh, can I say something?",
        "Is that correct Tom?",
    ),
    # About her, or not said to its end yet: not put to her.
    (
        detectors.addressed,
        WAKES,
        False,
        "about her",
        "I know he built Iliana to listen to the calls.",
        "Right or actually is Eliana on here?",
        "Hey Illiana, what did",
        "So, so Iliana is actually, uh, going to this website and the one good"
        " thing about Google meet is that all of this?",
        "And Illiana has the logs open, right?",
    ),
    # Named by one who may not wake her (her agent's setting), or by herself.
    (detectors.addressed, {}, False, "not theirs", "Hey Illiana, who owns billing?"),
    # Right after she spoke, a reply needs no "Hey Illiana" again.
    (
        detectors.addressed,
        REPLYING,
        True,
        "said back",
        "Can you tell us how a request reaches the database?",
        "The one from the traffic layer.",
        "And the database.",  # short, still asks
        "42.",
        "\u0414\u0430.",
    ),
    (
        detectors.addressed,
        REPLYING,
        False,
        "no reply",
        "Okay.",
        "Thank you.",
        "Got it, thanks!",
        "Were you able to hear that Tom?",  # to another in the call
        "No, she's only supposed to listen to me.",  # about her
    ),
    (detectors.addressed, WAKES, False, "said later", "The traffic layer one."),
    (
        detectors.addressed,
        REPLYING | {"addressee": ""},
        False,
        "said back by one who may not",
        "The traffic layer one.",
    ),
    # Over her, "Hold on." is a cut-in, not a question to answer next.
    (detectors.addressed, REPLYING | OVER, False, "over her", "Hold on."),
    (
        detectors.addressed,
        REPLYING | OVER,
        True,
        "asked over her",
        "Wait, which deploy?",
    ),
    # Said alone (her name and a greeting at most beside it), a stop stops
    # her at once, not waiting for the caption to end.
    (
        detectors.stop,
        REPLYING,
        True,
        "a stop",
        *STOPS,
    ),
    (detectors.addressed, REPLYING, False, "a stop, not asked", *STOPS),
    (detectors.stop, {}, False, "a stop by one who may not", "Stop."),
    (
        detectors.stop,
        WAKES,
        False,
        "no stop",
        "Stop the deploy and tell me why it failed.",
        "We should stop for lunch.",
        "We should stop for lunch, Illiana.",
    ),
    (
        detectors.cut_in,
        OVER,
        True,
        "a cut-in",
        "Wait.",
        "Hold on, which deploy?",
        "Sorry, can I jump in?",
    ),
    (
        detectors.cut_in,
        OVER,
        False,
        "no cut-in",
        "Yeah, right.",
        "Mm-hmm.",
        "Erm.",
        "Thanks, Illiana.",
        "Stop.",  # a stop's own
    ),
    (detectors.cut_in, WAKES, False, "not over her", "Hold on."),
    (detectors.cut_in, {"over": True}, False, "over her, may not", "Hold on."),
    # It says only a go-on (``GO_ONS``), as a stop says only a stop.
    (
        detectors.go_on,
        WAKES,
        True,
        "a go-on",
        "Go ahead, Illiana.",
        "Okay Illiana, carry on.",
        "Illiana, go on.",
    ),
    (detectors.go_on, REPLYING, True, "gone on back", "Sorry, you were saying."),
    # Told to do something, cut in on or not, is asked, never gone on past.
    (
        detectors.go_on,
        WAKES,
        False,
        "no go-on",
        "Illiana, what failed?",
        "Illiana, stop.",
        "Thanks, Illiana.",
        "Go ahead.",  # to anyone
        "Illiana set the owner to. Leonard bedner.",
        "Illiana, go ahead and close the ticket.",
    ),
    (detectors.go_on, {}, False, "a go-on, may not", "Go ahead, Illiana."),
    (detectors.go_on, REPLYING, False, "to another", "Go ahead, Tom."),
    # Said over her, it holds her: a cut-in, never also a go-on.
    (detectors.go_on, OVER, False, "holds her", "Illiana, hold on."),
]


@pytest.mark.parametrize(
    ("detector", "how", "found", "said"),
    [
        pytest.param(detector, how, found, said, id=f"{what}: {said[:40]}")
        for detector, how, found, what, *lines in ONES
        for said in lines
    ],
)
def test_what_a_line_is(
    detector: Callable[[Heard], str | None], how: dict[str, Any], found: bool, said: str
) -> None:
    assert detector(heard(said, **how)) == (said if found else None)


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
        # Whether she has anything to go on with is hers: with nothing, a
        # go-on is put to her as any line is.
        ("Illiana, go on.", "go on."),
    ],
)
def test_a_line_put_to_the_bot_by_name_wakes_it(said: str, asked: str) -> None:
    """Captions spell her as they hear her (Iliana, Eliana): a line that
    opens on her name, after a greeting at most, or closes on it, is put to
    her, asked or not (a tone asks what captions write as said); what she
    is asked is the rest of it."""
    assert detectors.addressed(heard(said, **WAKES)) == asked


WORDS = "The deploy failed at four because the cache was cold."


@pytest.mark.parametrize(
    ("before", "speaker", "text", "over"),
    [
        (("You", -2.0, "Leonard", WORDS), "Leonard", "Wait, which deploy?", True),
        (("You", -2.0, "Leonard", WORDS), "Leonard", "because the cache", False),
        (("You", 0.5, "Leonard", WORDS), "Leonard", "Wait, which deploy?", False),
        (("You", -2.0, "Leonard", WORDS), "Illiana", "Wait, which deploy?", False),
        # Read back after the call, the line before is anyone's: two people
        # talking over each other is not someone talking over her.
        (("Dana", -2.0, "Leonard", "It is late."), "Leonard", "Wait, which?", False),
        (None, "Leonard", "Wait.", False),
    ],
)
def test_a_line_begun_while_she_talks_is_over_her_unless_it_is_her_echo(
    before: Any, speaker: str, text: str, over: bool
) -> None:
    """``Before`` says how long before a line began she was last heard: below
    zero, her voice was still playing. Her own words heard back meanwhile
    are her echo, not someone over her."""
    assert detectors.talking_over(before, speaker, "Illiana", text) is over
