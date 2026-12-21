"""An agent's prompt is put together from parts written apart: its persona,
the sandbox rules, a call's manners, its length, each tool's own text. Two
of them telling her opposite things is not seen where either is written,
only by a model that then follows whichever is said more plainly: on a call
she read a card's figures out, added a view of her own and ran long, each
against a rule that was also in her prompt (2026-12-19).

Each pair here is two phrases that must not reach her together. ``KNOWN``
is the debt, by surface: a pair in it is fixed by taking one side out of
that surface's prompt, then out of ``KNOWN``; a pair is never added to it
to let a change through. It reads the phrases listed, no more: a contradiction nobody has named
is found by reading the prompt, not by this test.
"""

import pytest

# Chat's cards and a call's rules are both read: a stack needs both.
for needed in ("chat.cards", "voice.live_engines"):
    pytest.importorskip(f"app.services.ai.domains.{needed}", reason="no calls here")

from app.core.tools import get_tool, load_tools, registered_tool_names  # noqa: E402
from app.services.ai.domains.chat.cards import UNDRAWN  # noqa: E402
from app.services.ai.domains.chat.code_mode import with_sandbox_rules  # noqa: E402
from app.services.ai.domains.chat.prompts import (  # noqa: E402
    DEFAULT_SYSTEM_PROMPT,
    SPOKEN_SECTION,
    extended,
    length_section,
)
from app.services.ai.domains.voice.live_engines import (  # noqa: E402
    LIVE_CALL_INSTRUCTIONS,
)
from app.services.ai.models.answer_length import (  # noqa: E402
    DEFAULT_ANSWER_LENGTH,
    DEFAULT_CALL_LENGTH,
    SEEDED,
)

try:
    from app.services.meetings.domains.actions.live import IN_A_MEETING
except ImportError:  # a stack without meetings
    IN_A_MEETING = ""

# name: (one side, the other, in the words they are written in)
PAIRS: dict[str, tuple[str, str]] = {
    "length": ("at most five sentences", "A sentence or two"),
    "in-full": ("I answer in full", "A sentence or two"),
    "a-view": ("I have a view", "nothing they did not ask"),
    "what-next": ("what is worth looking at next", "what was asked and stop"),
    "beside-a-tool": (
        "What I write beside a tool call is shown at once",
        "What you write beside a tool call may never be heard",
    ),
}


def _tools() -> str:
    """Each tool's own text, as a script's functions carry it."""
    load_tools()
    return "\n".join(
        tool.func.__doc__ or ""
        for name in registered_tool_names()
        if (tool := get_tool(name)) is not None
    )


def _ruled(persona: str) -> str:
    return with_sandbox_rules(persona, code_mode=True)


# ponytail: the parts joined here, not the prompt as a turn builds it (the
# map and her memory are read from the app then); build it from the
# service if a contradiction ever hides in one of those.
SURFACES = {
    "typed": lambda: [
        _ruled(DEFAULT_SYSTEM_PROMPT),
        length_section(SEEDED, DEFAULT_ANSWER_LENGTH),
        _tools(),
    ],
    "call": lambda: [
        _ruled(extended(DEFAULT_SYSTEM_PROMPT, SPOKEN_SECTION)),
        LIVE_CALL_INSTRUCTIONS,
        length_section(SEEDED, DEFAULT_CALL_LENGTH),
        _tools(),
        UNDRAWN,  # with a script's result, on a heard turn
    ],
}
KNOWN: dict[str, set[str]] = {"typed": set(), "call": set()}
if IN_A_MEETING:
    # In a meeting she is the typed agent under a meeting's manners
    # (``meetings.bot.voice``): the "except how you answer" a call had,
    # still to be given a section of its own as a call was (``extended``).
    SURFACES["meeting"] = lambda: [
        _ruled(DEFAULT_SYSTEM_PROMPT),
        IN_A_MEETING,
        length_section(SEEDED, DEFAULT_CALL_LENGTH),
        _tools(),
    ]
    PAIRS["no-cards"] = ("go in a card under it, asked or not", "Do not draw cards")
    KNOWN["meeting"] = {"length", "in-full", "no-cards"}


def test_the_tools_text_is_read() -> None:
    assert "Draw a card under your answer" in _tools()


def test_each_side_of_a_pair_is_still_written_somewhere() -> None:
    """A side reworded is a pair that matches nothing, and reads below as
    fixed: update the pair to the new words, or delete it once one side is
    gone for good."""
    text = " ".join(
        "\n".join(p for parts in SURFACES.values() for p in parts()).split()
    )
    gone = {name for name, sides in PAIRS.items() if not all(s in text for s in sides)}

    assert not gone, f"reworded or gone: update or delete {sorted(gone)}"


@pytest.mark.parametrize("surface", SURFACES)
def test_a_prompt_does_not_tell_her_opposite_things(surface: str) -> None:
    text = " ".join("\n".join(SURFACES[surface]()).split())
    found = {name for name, sides in PAIRS.items() if all(s in text for s in sides)}

    assert found == KNOWN[surface], (
        f"{surface}: new {sorted(found - KNOWN[surface])}, "
        f"fixed (take out of KNOWN) {sorted(KNOWN[surface] - found)}"
    )


def test_a_calls_length_leaves_the_card_to_the_call() -> None:
    """What is said beside a card has one wording (``cards.SAY``): the
    length a call ends on said it a third way."""
    assert "card" not in SEEDED[DEFAULT_CALL_LENGTH]


def test_the_reminder_to_draw_sets_no_rule_of_its_own() -> None:
    """Which figures go on a card is the call's rule (``live_engines``);
    the reminder with a script's result said it a third way ("More than
    one figure")."""
    assert "figure" not in UNDRAWN
