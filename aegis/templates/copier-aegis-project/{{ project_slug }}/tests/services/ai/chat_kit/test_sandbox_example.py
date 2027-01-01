"""The sandbox rules' example script (``code_mode.EXAMPLE``) passes the type
check Code Mode holds a first script to, against the real stub of the tool
it calls, as a script reads it (``as_answered``): an example that fails
the check teaches every first script to fail.

Lives in the chat_kit test package: Code Mode (and Monty) ship with the
pydantic-ai loop, which langchain-framework stacks prune.
"""

from collections.abc import Callable
from dataclasses import replace
import re
from textwrap import indent
from typing import Any, NotRequired, TypedDict

from pydantic_ai import Tool
from pydantic_ai_harness.code_mode._toolset import CodeModeToolset
import pydantic_monty
import pytest

from app.core.tools import get_tool, load_tools_once
from app.services.ai.domains.chat.chat_kit.run_code_guard import as_answered
from app.services.ai.domains.chat.code_mode import EXAMPLE, SANDBOX_RULES
from app.services.system.tools import errors


def run_checked(script: str, *tools: Callable[..., Any]) -> None:
    """``script`` through the check, against ``tools`` as she is given them.
    Past it the script runs, where a stub has no body to call."""
    given = {}
    for tool in tools:
        declared = Tool(tool, takes_ctx=False).tool_def
        given[declared.name] = replace(
            declared, return_schema=as_answered(declared.return_schema)[0]
        )
    stubs = CodeModeToolset._build_type_check_stubs(given, ())
    with (
        pydantic_monty.Monty() as monty,
        monty.checkout(type_check=True, type_check_stubs=stubs) as session,
        pytest.raises(pydantic_monty.MontyRuntimeError, match="NameError"),
    ):
        session.feed_run(script)


def test_the_example_passes_the_sandbox_type_check() -> None:
    run_checked(EXAMPLE, errors)


def test_every_script_her_finance_map_gives_her_passes_it_too() -> None:
    """A question's script is copied as it stands (``prompts.asked``): one
    the check refuses costs a turn each time it is asked."""
    prompts = pytest.importorskip(
        "app.services.finance.domains.detection.analyst.prompts"
    )
    load_tools_once()
    for ask in prompts.FINANCE_ASKS:
        assert indent(ask.script, "    ") in prompts.FINANCE_CHAT_SYSTEM_PROMPT
        called = {get_tool(name) for name in re.findall(r"await (\w+)\(", ask.script)}
        assert None not in called, ask.said
        run_checked(ask.script, *(tool.func for tool in called if tool))


class Job(TypedDict):
    schedule: NotRequired[str | None]  # left out where there is none (``absent``)


class Jobs(TypedDict):
    jobs: list[Job]


async def jobs() -> Jobs:
    """Every job, with its schedule if it has one."""
    return {"jobs": []}


def test_a_field_that_may_be_none_is_read_as_the_rule_shows() -> None:
    """A ``.get`` default stands in for a missing key, not for None, so the
    check refuses it where it takes the rule's own spelling."""
    script = 'for item in (await jobs())["jobs"]:\n    print({})'
    shown = '(item.get("schedule") or "").lower()'
    assert f"`{shown}`" in SANDBOX_RULES
    run_checked(script.format(shown), jobs)

    with pytest.raises(pydantic_monty.MontyTypingError, match="`lower` is not defined"):
        run_checked(script.format('item.get("schedule", "").lower()'), jobs)
