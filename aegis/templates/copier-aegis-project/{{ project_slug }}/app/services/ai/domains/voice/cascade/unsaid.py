"""An answer read before it is said: a chain call's is written whole
first, so one that breaks a call's rules goes back to her, unheard, once a
reason. Told the same in her prompt a local model kept to it about half
the time; sent back it drew the card 13 times of 13, and answers of 660 to
930 characters came back at 132 to 214 (2026-12-22).
"""

import re

from app.services.ai.domains.chat import cards
from app.services.ai.domains.voice.lines import line

# Figures said with no card up: as many as a card is for (``draw_card``:
# three or more, ranked). Two held against each other are said well enough.
FIGURES_SAID = 3
# "A sentence or two" (the brief length), with room for a long pair.
BRIEF_CHARS = 320

_NUMBER = (
    r"(?:\d+(?:[.,]\d+)*|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
    r"twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|"
    r"(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|million|billion)"
)
_FIGURE = re.compile(
    rf"\b{_NUMBER}(?:(?:[\s-]+(?:and\s+|point\s+)?){_NUMBER})*\b", re.IGNORECASE
)


def figures(text: str) -> int:
    """How many figures ``text`` says, in words or digits; "one" alone is a
    pronoun more often than a figure."""
    return sum(found.casefold() != "one" for found in _FIGURE.findall(text))


class Check:
    """What one call holds her answers to: ``brief``, its length is a
    sentence or two; ``draws``, she can draw a card."""

    def __init__(self, *, brief: bool = False, draws: bool = False) -> None:
        self._brief, self._draws = brief, draws
        self._told: set[str] = set()
        self._cards: int | None = None

    def begin(self) -> None:
        """What comes next is another answer: nothing sent back for it yet,
        no card of its own up. Not where words are heard: the caller going
        on before she answers leaves the card she drew for them up."""
        self._told.clear()
        self._cards = cards.up()

    def fault(self, text: str) -> str | None:
        """What to send back in place of saying ``text``; None to say it."""
        bare = self._draws and cards.up() is not None and cards.up() == self._cards
        if bare and figures(text) >= FIGURES_SAID and "undrawn" not in self._told:
            found = "undrawn"
        elif self._brief and len(text) > BRIEF_CHARS and "too_long" not in self._told:
            found = "too_long"
        else:
            return None
        self._told.add(found)
        return line(found)
