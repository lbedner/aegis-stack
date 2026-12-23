"""A ``run_code`` result, for tests of what is done with one after it ran."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pydantic_ai.messages import ToolReturn


def script_result(
    tool: str, answer: Any, args: dict[str, Any] | None = None
) -> ToolReturn:
    """A script's result, having made one call that ``answer``ed."""
    # Not at the top: a stack on another framework imports the tests too.
    from pydantic_ai.messages import ToolCallPart, ToolReturn, ToolReturnPart

    return ToolReturn(
        return_value={"output": "read"},
        metadata={
            "tool_calls": {"c__1": ToolCallPart(tool, args or {}, "c__1")},
            "tool_returns": {"c__1": ToolReturnPart(tool, answer, "c__1")},
        },
    )
