"""An answer read before it is said: a chain call's is written whole
first, so one that reads figures out with no card up, or runs long, goes
back to her once and is never heard."""

from collections.abc import AsyncIterator, Callable
from typing import Any

from pydantic_ai import Agent
from pydantic_ai.messages import (
    ModelMessage,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall
import pytest

from app.services.ai.domains.chat import cards
from app.services.ai.domains.voice.cascade import unsaid, words
from app.services.ai.domains.voice.lines import line
from tests._cascade import ask, chain

FIGURES = (
    "You spent four thousand one hundred dollars: two thousand and ninety on "
    "the mortgage, six hundred and twelve on food, and three hundred on gas."
)
SHORT = "Mostly the mortgage, then food."
LONG = "It is going well, and there is more to say about that. " * 8


@pytest.mark.parametrize(
    ("text", "count"),
    [
        (FIGURES, 4),
        (SHORT, 0),
        ("One of them is far ahead, and no one minds.", 0),
        ("It is twenty-three thousand four hundred and ninety-nine.", 1),
        ("$1,492.03 of $2,000, or 74%.", 3),
        ("Sales were 10, 20, 30 and then 40 over the weeks.", 4),
    ],
)
def test_a_figure_is_counted_in_words_or_digits(text: str, count: int) -> None:
    assert unsaid.figures(text) == count


@pytest.mark.parametrize(
    ("heard", "thinking"),
    [
        ("Um.", True),
        ("Hm, uh...", True),
        ("Um, yes.", False),
        ("Umbrella", False),
        ("42.", False),
        ("Да.", False),
    ],
)
def test_only_sounds_of_thinking_are_no_question(heard: str, thinking: bool) -> None:
    assert words.filler(heard) is thinking


Write = Callable[[list[str], bool], str | None]


async def _call(
    write: Write, *, shown: bool = True, brief: bool = True, draws: bool = True
) -> tuple[list[str], list[list[str]]]:
    """What was said in two turns of a call, and the words of theirs she
    read at each request; ``write`` gives her answer from the latest words
    and whether a card is up (None: she draws one)."""
    read: list[list[str]] = []
    up = False

    async def brain(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[Any]:
        words = [
            str(part.content)
            for message in messages
            for part in message.parts
            if isinstance(part, UserPromptPart)
        ]
        read.append(words)
        answer = write(words, up)
        if answer is None:
            yield {0: DeltaToolCall("draw", "{}", tool_call_id=f"c{len(read)}")}
        else:
            yield answer

    agent = Agent()

    @agent.tool_plain
    def draw() -> str:
        """Draw it."""
        nonlocal up
        up = True
        cards.staged("card-1")
        return "drawn"

    call = chain(brain, check=unsaid.Check(brief=brief, draws=draws))
    with cards.card_stage(heard=shown):
        async with agent.realtime(call).session() as session:
            await ask(session)
            turns = 0
            async for event in session:  # once: a session is read by one loop
                if isinstance(event, RealtimeTurnCompleteEvent):
                    turns += 1
                    if turns == 2:
                        break
                    await ask(session)
            history = session.all_messages()
    said = [
        part.transcript or ""
        for message in history
        for part in message.parts
        if isinstance(part, SpeechPart) and part.speaker == "assistant"
    ]
    return said, read


async def test_figures_with_no_card_up_are_drawn_before_a_word_is_said() -> None:
    def write(words: list[str], up: bool) -> str | None:
        if words[-1] == line("undrawn"):
            return SHORT if up else None
        return FIGURES

    said, read = await _call(write)

    assert said[0] == SHORT
    # What was sent back is not in what she reads on the next question.
    assert line("undrawn") not in read[-1][:-1]


async def test_a_long_answer_is_shortened_before_a_word_is_said() -> None:
    said, _ = await _call(
        lambda words, up: SHORT if words[-1] == line("too_long") else LONG
    )

    assert said == [SHORT, SHORT]


async def test_an_answer_is_sent_back_once_for_each_reason_then_said() -> None:
    """She holds to it: said as it is, never a call gone quiet."""
    said, read = await _call(lambda words, up: LONG + FIGURES)

    assert len(said) == 2 and all("mortgage" in one for one in said)
    assert len(read) == 6


@pytest.mark.parametrize(
    ("answer", "asked"),
    [
        (FIGURES, {"shown": False}),  # a meeting's room sees no card
        (FIGURES, {"draws": False}),  # an agent that cannot draw one
        (LONG, {"brief": False}),  # a longer length was chosen for its calls
        (SHORT, {}),
    ],
)
async def test_an_answer_with_nothing_wrong_is_said_at_once(
    answer: str, asked: dict[str, bool]
) -> None:
    said, read = await _call(lambda words, up: answer, **asked)

    assert len(said) == len(read) == 2


@pytest.mark.parametrize(
    ("written", "said"),
    [
        (f"{SHORT} Want me to dig into it?", SHORT),
        (f"{SHORT} Would you like me to compare it with May?", SHORT),
        (f"{SHORT} Anything else?", SHORT),
        # hung on the end of what she said, not a sentence of its own
        ("Thirteen are unfiled \u2014 want me to sort them?", "Thirteen are unfiled."),
        ("Want me to file both?", "Want me to file both?"),
        # a question of its own, and a fact, after a comma
        ("Before I file it, shall I use July's?",) * 2,
        ("If he moves, let me know if the address changes.",) * 2,
        (f"{SHORT} Which one did you mean?", f"{SHORT} Which one did you mean?"),
    ],
)
async def test_the_offer_an_answer_closes_on_is_not_said(
    written: str, said: str
) -> None:
    heard, _ = await _call(lambda words, up: written)

    assert " ".join(heard[:1]) == said


def test_a_card_drawn_before_the_caller_went_on_still_counts() -> None:
    """Talked over before she said a word, she answers with it up: sent
    back to draw, she drew it twice."""
    check = unsaid.Check(draws=True)
    with cards.card_stage(heard=True):
        check.begin()
        assert check.fault(FIGURES) == line("undrawn")
        cards.staged("card-1")
        assert check.fault(FIGURES) is None

        check.begin()  # said: the next answer needs one of its own
        assert check.fault(FIGURES) == line("undrawn")
