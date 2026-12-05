"""How a script is written in the sandbox (``code_mode.SANDBOX_RULES``):
part of an agent's prompt exactly while code mode is on, whatever its
persona, and once."""

from app.core.steps import SCRIPT, doing
from app.services.ai.domains.chat.code_mode import (
    EXAMPLE,
    SANDBOX_RULES,
    with_sandbox_rules,
)

PERSONA = "I'm Illiana."


def test_the_rules_ride_code_mode() -> None:
    assert with_sandbox_rules(PERSONA, code_mode=False) == PERSONA
    ruled = with_sandbox_rules(PERSONA, code_mode=True)
    assert ruled.startswith(PERSONA) and ruled.endswith(SANDBOX_RULES)


def test_a_persona_that_carries_them_already_carries_them_once() -> None:
    """A row seeded when the rules lived in its persona (the finance
    assistant's) is not told twice."""
    stored = with_sandbox_rules(PERSONA, code_mode=True)
    assert with_sandbox_rules(stored, code_mode=True) == stored


def test_a_persona_carrying_old_rules_gets_the_current_ones() -> None:
    """The finance assistant's row kept the rules it was seeded with -
    an example script for a mode since removed, "state persists between
    calls" - and the current ones never reached her. The rules a row
    carries are replaced, and what follows them in it is kept."""
    old = (
        f"{PERSONA}\n\n## SANDBOX RULES\n\nState persists.\n\n## MEMORY\n\nSave facts."
    )

    ruled = with_sandbox_rules(old, code_mode=True)

    assert "State persists." not in ruled
    assert ruled.count("## SANDBOX RULES") == 1
    assert ruled.startswith(f"{PERSONA}\n\n## MEMORY\n\nSave facts.")
    assert ruled.endswith(SANDBOX_RULES)


def test_the_example_says_what_it_is_for() -> None:
    """A script's first comment is what a viewer sees of it
    (``steps.doing``), so the script a first one copies opens with one."""
    assert doing("run_code", EXAMPLE) != SCRIPT
