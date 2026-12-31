"""The first message names the conversation - as ONE line.

History lists render the title in a single-row tile; a pasted
multi-line message used to become a multi-line title and break the
layout, so the title flattens whitespace before truncating.
"""

import pytest

from app.services.ai.domains.chat.titles import conversation_title


@pytest.mark.parametrize(
    ("message", "title"),
    [
        ("Pay the dentist", "Pay the dentist"),
        ("x" * 60, "x" * 60),
        ("x" * 61, "x" * 57 + "..."),
        ("what's\n\nmy   balance\tthis month", "what's my balance this month"),
        # Flattened first, then cut: 70 characters as typed, 36 as shown.
        ("word" + " " * 30 + "\n\n" + "x" * 31, "word " + "x" * 31),
        ("ab\n" * 30, ("ab " * 19)[:57] + "..."),
    ],
)
def test_the_first_message_is_the_title_on_one_short_line(
    message: str, title: str
) -> None:
    assert conversation_title(message) == title
