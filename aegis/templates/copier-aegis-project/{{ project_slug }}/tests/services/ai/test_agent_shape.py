"""Every agent someone talks to is Illiana in one shape: who she is, what
she knows, which tool she reaches for, how she answers. A rule for how she
answers is then written once and reaches all of them; one whose section was
called something else ("HOW TO ANSWER") kept its typed rules on a call and
was passed over by every fix to the shared ones (2026-12-22)."""

from dataclasses import replace
from typing import Any

import pytest

pytest.importorskip("app.services.ai.fixtures.agent_fixtures")

from app.core.chat_transcript import DRAW_CARD  # noqa: E402
from app.services.ai import fixtures  # noqa: E402
from app.services.ai.domains.chat.agent_loader import (  # noqa: E402
    default_agent_config,
)
from app.services.ai.domains.chat.prompts import (  # noqa: E402
    ANSWERS,
    SPOKEN_SECTION,
    extended,
    sections,
)

SHAPE = ["", "## what i know", "## which tool i reach for", "## how i answer"]
TALKED_TO = [d for d in fixtures.agent_definitions() if d.get("code_mode")]
TYPED = [d for d in TALKED_TO if not d.get("extends")]
HEARD = [d for d in TALKED_TO if d.get("extends")]


def _slug(definition: dict[str, Any]) -> str:
    return str(definition["slug"])


@pytest.mark.parametrize("agent", TYPED, ids=_slug)
def test_an_agent_is_her_in_the_one_shape(agent: dict[str, Any]) -> None:
    laid = sections(agent["system_prompt"])

    assert [heading for heading, _ in laid][: len(SHAPE)] == SHAPE
    assert laid[0][1].startswith("I'm Illiana.")
    assert dict(laid)["## how i answer"].endswith(ANSWERS.strip())
    assert DRAW_CARD in agent["tools"]  # which her answers are told to use


@pytest.mark.parametrize("agent", HEARD, ids=_slug)
def test_an_agent_on_a_call_answers_by_the_one_spoken_section(
    agent: dict[str, Any],
) -> None:
    parent = next(d for d in TYPED if d["slug"] == agent["extends"])
    heard = extended(parent["system_prompt"], agent["system_prompt"])

    assert agent["system_prompt"] == SPOKEN_SECTION
    assert not agent["tools"]  # inherited, so an edit there reaches both
    assert ANSWERS.strip() not in heard and heard.count("## How I answer") == 1


def test_an_agent_no_voice_was_named_for_answers_a_call_the_same_way() -> None:
    """A page or a meeting that names the typed agent: its calls were
    answered by its typed rules."""
    typed = default_agent_config()
    called = typed.on_a_call()

    assert called.system_prompt == extended(typed.system_prompt, SPOKEN_SECTION)
    assert ANSWERS.strip() not in called.system_prompt
    assert called.answer_section == typed.call_section
    own = replace(typed, extends="assistant", system_prompt="Theirs.")
    assert own.on_a_call().system_prompt == "Theirs."


def test_every_agent_talked_to_has_its_voice() -> None:
    assert {d["extends"] for d in HEARD} == {d["slug"] for d in TYPED}
