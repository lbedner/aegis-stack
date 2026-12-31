"""Tests for system prompt assembly (persona override)."""

import pytest

from app.services.ai.domains.chat.prompts import (
    DEFAULT_SYSTEM_PROMPT,
    SPOKEN_SECTION,
    build_system_prompt,
    extended,
)

MEMORY = "<user_memory>\n- [food] vegan\n</user_memory>"
PARENT = "I'm her.\n\n## What I know\n- The app.\n\n## How I answer\n- At length."
CHILD = "## How I answer\n- Aloud."


@pytest.mark.parametrize(
    ("given", "opens", "holds"),
    [
        ({}, "I'm Illiana.", []),
        # The sections after it stay, whoever she is.
        (
            {"persona": "You are Custom.", "memory_context": MEMORY},
            "You are Custom.",
            [MEMORY],
        ),
        (
            {"persona": "You are Custom.", "current_model": "gpt-x"},
            "You are Custom.",
            ["gpt-x"],
        ),
        ({"memory_context": MEMORY}, "I'm Illiana.", [MEMORY]),
    ],
)
def test_a_prompt_is_its_persona_then_the_sections_that_have_something(
    given: dict[str, str], opens: str, holds: list[str]
) -> None:
    prompt = build_system_prompt(**given)

    assert prompt.startswith(opens)
    assert ("I'm Illiana" in prompt) is ("persona" not in given)
    assert ("## Saved User Memory" in prompt) is ("memory_context" in given)
    assert all(said in prompt for said in holds)


def test_the_seeded_persona_is_the_prompt_she_runs_on() -> None:
    """The seeded row holds the whole persona, editable like any other:
    it held a marker the code swapped for a built-in one, so the row said
    one thing and she ran on another (2026-10-16)."""
    assert build_system_prompt() == build_system_prompt(persona=DEFAULT_SYSTEM_PROMPT)


def test_a_section_an_agent_shares_with_its_parent_takes_its_place() -> None:
    """Her voice was her typed prompt with "everything below applies,
    except how you answer" put first: both ways of answering reached
    the model, eight lines against eight, and it followed the typed
    ones (2026-12-19). A section the child names as its parent does is
    the parent's replaced; what it has under no shared heading still
    goes first."""
    assert extended(PARENT, CHILD) == (
        "I'm her.\n\n## What I know\n- The app.\n\n## How I answer\n- Aloud."
    )
    assert extended(PARENT, "Whisper.\n\n## Manners\n- Kind.") == (
        "Whisper.\n\n## Manners\n- Kind.\n\n" + PARENT
    )
    # A heading typed a little off is the same heading: a near miss
    # put both sections back in her prompt with nothing to show it.
    assert "At length" not in extended(PARENT, "## how I Answer  \n- Aloud.")
    # Twice in the child, both are kept; twice in the parent, once.
    twice = extended(PARENT + "\n\n## How I answer\n- Again.", CHILD + "\n\n" + CHILD)
    assert twice.count("- Aloud.") == 2 and "Again" not in twice


def test_on_a_call_she_answers_one_way() -> None:
    heard = extended(DEFAULT_SYSTEM_PROMPT, SPOKEN_SECTION)

    assert heard.count("## How I answer") == 1
    assert SPOKEN_SECTION.strip() in heard
    assert "## What I know" in heard  # who she is and what she knows stay
