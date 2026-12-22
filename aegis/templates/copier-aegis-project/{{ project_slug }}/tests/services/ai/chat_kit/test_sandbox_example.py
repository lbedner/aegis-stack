"""The sandbox rules' example script (``code_mode.EXAMPLE``) passes the type
check Code Mode holds a first script to, against the real stub of the tool
it calls, as a script reads it (``as_answered``): an example that fails
the check teaches every first script to fail.

Lives in the chat_kit test package: Code Mode (and Monty) ship with the
pydantic-ai loop, which langchain-framework stacks prune.
"""

from dataclasses import replace

from pydantic_ai import Tool
from pydantic_ai_harness.code_mode._toolset import CodeModeToolset
import pydantic_monty
import pytest

from app.services.ai.domains.chat.chat_kit.run_code_guard import as_answered
from app.services.ai.domains.chat.code_mode import EXAMPLE
from app.services.system.tools import errors


def test_the_example_passes_the_sandbox_type_check() -> None:
    tool = Tool(errors, takes_ctx=False).tool_def
    read = replace(tool, return_schema=as_answered(tool.return_schema)[0])
    stubs = CodeModeToolset._build_type_check_stubs({"errors": read}, ())
    with (
        pydantic_monty.Monty() as monty,
        monty.checkout(type_check=True, type_check_stubs=stubs) as session,
    ):
        # Past the check it runs, where the stub has no body to call.
        with pytest.raises(pydantic_monty.MontyRuntimeError, match="NameError"):
            session.feed_run(EXAMPLE)
