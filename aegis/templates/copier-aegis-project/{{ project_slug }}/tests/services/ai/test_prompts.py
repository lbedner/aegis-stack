"""Tests for system prompt assembly (persona override)."""

from app.services.ai.domains.chat.prompts import (
    DEFAULT_SYSTEM_PROMPT,
    build_system_prompt,
    sections,
)


def _section(heading: str) -> str:
    """One of the persona's sections, by its heading."""
    return dict(sections(DEFAULT_SYSTEM_PROMPT))[heading.casefold()]


class TestPersonaOverride:
    def test_default_prompt_uses_builtin_persona(self) -> None:
        prompt = build_system_prompt()

        assert prompt.startswith("I'm Illiana.")

    def test_persona_replaces_builtin_block(self) -> None:
        prompt = build_system_prompt(persona="You are Custom.")

        assert prompt.startswith("You are Custom.")
        assert "I'm Illiana" not in prompt

    def test_persona_keeps_the_sections_after_it(self) -> None:
        """A custom persona still gets the sections appended after it."""
        prompt = build_system_prompt(
            persona="You are Custom.",
            memory_context="<user_memory>\n- [food] vegan\n</user_memory>",
        )

        assert prompt.startswith("You are Custom.")
        assert "- [food] vegan" in prompt


class TestThePersonaIsTheRow:
    """The seeded row holds the whole persona, editable like any other:
    it held a marker the code swapped for a built-in one, so the row said
    one thing and she ran on another (2026-10-16)."""

    def test_the_seeded_persona_is_the_prompt_she_runs_on(self) -> None:
        assert build_system_prompt() == build_system_prompt(
            persona=DEFAULT_SYSTEM_PROMPT
        )

    def test_an_edited_persona_still_knows_its_model(self) -> None:
        prompt = build_system_prompt(persona="You are Custom.", current_model="gpt-x")

        assert "gpt-x" in prompt


class TestMemoryContext:
    def test_memory_context_section_is_appended(self) -> None:
        prompt = build_system_prompt(
            memory_context="<user_memory>\n- [food] vegan\n</user_memory>",
        )

        assert "## Saved User Memory" in prompt
        assert "<user_memory>" in prompt
        assert "- [food] vegan" in prompt

    def test_no_memory_context_no_section(self) -> None:
        prompt = build_system_prompt()

        assert "## Saved User Memory" not in prompt


class TestThePersonaKeepsHerShort:
    """A local model followed every "say more" line at once and called a
    tool per part (2026-11-19): the plain answer has a size, and the tool
    for a question is named."""

    def test_a_plain_answer_has_a_size(self) -> None:
        assert "120 words" in DEFAULT_SYSTEM_PROMPT

    def test_she_is_not_told_to_close_on_an_offer(self) -> None:
        """Her length's rule (``answer_length.RULE``) says never to: told
        both, a local model closed every answer on one (2026-12-17)."""
        assert "offering to" not in DEFAULT_SYSTEM_PROMPT

    def test_the_length_rule_leaves_her_words_before_a_tool_alone(self) -> None:
        """It closed every prompt with "what you wrote before a tool call
        was already read ... add only what the result changed", over
        anything above. On a call those words are never said
        (``cascade.voice.Lines``), so she would add to an answer nobody
        heard; typed, her persona already says it."""
        from app.services.ai.models.answer_length import RULE, SEEDED

        assert "tool call" not in SEEDED[RULE]
        assert "beside a tool call" in DEFAULT_SYSTEM_PROMPT

    def test_a_section_an_agent_shares_with_its_parent_takes_its_place(
        self,
    ) -> None:
        """Her voice was her typed prompt with "everything below applies,
        except how you answer" put first: both ways of answering reached
        the model, eight lines against eight, and it followed the typed
        ones (2026-12-19). A section the child names as its parent does is
        the parent's replaced; what it has under no shared heading still
        goes first."""
        from app.services.ai.domains.chat.prompts import extended

        parent = (
            "I'm her.\n\n## What I know\n- The app.\n\n## How I answer\n- At length."
        )
        child = "## How I answer\n- Aloud."

        assert extended(parent, child) == (
            "I'm her.\n\n## What I know\n- The app.\n\n## How I answer\n- Aloud."
        )
        assert extended(parent, "Whisper.\n\n## Manners\n- Kind.") == (
            "Whisper.\n\n## Manners\n- Kind.\n\n" + parent
        )
        # A heading typed a little off is the same heading: a near miss
        # put both sections back in her prompt with nothing to show it.
        assert "At length" not in extended(parent, "## how I Answer  \n- Aloud.")
        # Twice in the child, both are kept; twice in the parent, once.
        twice = extended(
            parent + "\n\n## How I answer\n- Again.", child + "\n\n" + child
        )
        assert twice.count("- Aloud.") == 2 and "Again" not in twice

    def test_on_a_call_she_answers_one_way(self) -> None:
        from app.services.ai.domains.chat.prompts import SPOKEN_SECTION, extended

        heard = extended(DEFAULT_SYSTEM_PROMPT, SPOKEN_SECTION)

        assert heard.count("## How I answer") == 1
        assert "I have a view" not in heard and "I have a view" in DEFAULT_SYSTEM_PROMPT
        assert "## What I know" in heard  # who she is and what she knows stay

    def test_her_spoken_section_leaves_cards_and_tools_to_the_call(self) -> None:
        """A card on a call and what is heard of words beside a tool are
        the call's to say (``LIVE_CALL_INSTRUCTIONS``): written here too,
        a rule was changed in one place and still said the old way by
        the other."""
        from app.services.ai.domains.chat.prompts import SPOKEN_SECTION

        assert "card" not in SPOKEN_SECTION
        assert "beside a tool" not in SPOKEN_SECTION

    def test_her_spoken_section_leaves_length_to_her_call_length(self) -> None:
        """A voice agent's call length is picked on its row
        (``answer_length``): a count written here too would hold whatever
        was picked."""
        from app.services.ai.domains.chat.prompts import SPOKEN_SECTION

        assert "sentence" not in SPOKEN_SECTION
        assert "offer" not in SPOKEN_SECTION

    def test_the_tool_for_a_question_is_named(self) -> None:
        section = _section("## Which tool I reach for")

        assert "one ontology call" in section and "not also" in section
        assert "a list of ids" in section

    def test_health_takes_the_parts_name_not_its_map_id(self) -> None:
        """The map's ids (``component:worker``) are the ontology's; the
        health tool wants the bare name, and a model shown only the id
        passed ``component:backend`` to it (eval, 2026-11-20)."""
        section = _section("## Which tool I reach for")

        assert '``component="backend"``' in section
