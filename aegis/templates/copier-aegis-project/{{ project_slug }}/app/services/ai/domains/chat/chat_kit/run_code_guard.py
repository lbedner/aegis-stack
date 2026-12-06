"""The guard around code mode's ``run_code`` (``agent_capabilities``).

One script per user at a time, a script that failed calling a write tool
(writes stay out of the sandbox) is told to call it directly, a script
function called as a tool of its own runs in a script, and the tool asks
for one script per answer rather than a REPL.
"""

import asyncio
from dataclasses import replace
import re
from typing import Any
import weakref

from app.core.tools import RUN_CODE

# The harness describes run_code as a REPL, which invites a peek-then-compute
# pair of calls; each call is a whole model turn over the whole context.
_REPL = "State is preserved between calls (REPL-style)."
ONE_SCRIPT = (
    "Send ONE complete script per answer: every read it needs (loops and "
    "several reads are fine), then the computation. Each read's return "
    "shape is typed below: never print one to peek at it first."
)

# How the sandbox says a name is not there: its checker before the script
# runs, or the interpreter when it does.
_NOT_IN_THE_SANDBOX = re.compile(
    r"Unknown function: (\w+)|Name `(\w+)` used when not defined"
)


def native_write_hint(message: str, natives: frozenset[str]) -> str | None:
    """What to tell a model that called a write tool from inside a script.

    Writes stay out of the sandbox (they must surface as their own tool
    call), so a script calling one fails "Unknown function". A model told
    only that retried the identical script and stalled: an error that only
    says what went wrong leaves it nothing to try. None when the missing
    name is not one of ``natives``."""
    for match in _NOT_IN_THE_SANDBOX.finditer(message):
        name = match.group(1) or match.group(2)
        if name in natives:
            return (
                f"`{name}` is its own tool, not a function inside {RUN_CODE}: "
                f"work out what it needs in {RUN_CODE}, then call `{name}` "
                "directly as a separate tool call."
            )
    return None


def in_scripts(response: Any, parameters: Any) -> Any:
    """``response`` with each call to a name ``parameters`` does not
    declare, when it declares ``run_code``, sent as the script it meant.

    Code mode declares run_code and keeps every read inside it; a model
    that calls one directly heard "Unknown tool name", listing only
    run_code, and on a call told the caller it could not reach the web.
    Its own arguments go into a one-line script, so the call it meant
    runs. Both runtimes that turn a response into tool calls go through
    here: typed turns (``run_code_guard``) and calls, whose model-request
    hooks do not run (the voice cascade)."""
    from pydantic_ai.messages import ToolCallPart

    declared = {t.name for t in (*parameters.function_tools, *parameters.output_tools)}

    def stray(part: Any) -> bool:
        return isinstance(part, ToolCallPart) and part.tool_name not in declared

    if RUN_CODE not in declared or not any(map(stray, response.parts)):
        return response
    parts = [_in_a_script(p) if stray(p) else p for p in response.parts]
    return replace(response, parts=parts)


def _in_a_script(call: Any) -> Any:
    args = ", ".join(f"{k}={v!r}" for k, v in call.args_as_dict().items())
    code = f"# {call.tool_name}\nprint(await {call.tool_name}({args}))"
    # A provider's own id names the call it stored; this is a new one.
    return replace(call, tool_name=RUN_CODE, args={"code": code}, id=None)


# One lock per user while any of their scripts is running or waiting; weak
# values, so an idle user's lock goes away on its own.
# ponytail: per process; a multi-worker webserver allows one run per user
# per worker. Move to a Redis lock if the webserver scales out.
_RUN_CODE_LOCKS: weakref.WeakValueDictionary[str | None, asyncio.Lock] = (
    weakref.WeakValueDictionary()
)


def run_code_guard(granted: frozenset[str]) -> Any:
    """A capability around each ``run_code`` call; every other tool passes
    straight through.

    One script per user at a time: a second WAITS rather than failing (a
    model often sends two run_code calls in one response, and a refusal
    would just come back as a retry), keyed on the turn's user
    (``current_user_id``, bound by every chat runtime); calls with none
    bound (MCP) share a single lock. And a script that failed calling one
    of the write tools in ``granted`` is told to call it directly
    (``native_write_hint``). A script function sent as a tool of its own
    runs in a script (``in_scripts``). Its description asks for
    ``ONE_SCRIPT``.
    """
    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
    from pydantic_ai.exceptions import ToolRetryError
    from pydantic_ai.toolsets import PreparedToolset
    from pydantic_ai_harness import CodeMode

    from app.services.ai.domains.chat.user_memory import current_user_id

    async def _one_script(ctx: Any, tool_defs: list[Any]) -> list[Any]:
        return [
            replace(tool, description=tool.description.replace(_REPL, ONE_SCRIPT))
            if tool.name == RUN_CODE and tool.description
            else tool
            for tool in tool_defs
        ]

    class _RunCodeGuard(AbstractCapability[Any]):
        # Outside CodeMode, the only layer whose tools include run_code.
        def get_ordering(self) -> CapabilityOrdering:
            return CapabilityOrdering(position="outermost", wraps=[CodeMode])

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return PreparedToolset(toolset, _one_script)

        async def after_model_request(
            self, ctx: Any, *, request_context: Any, response: Any
        ) -> Any:
            return in_scripts(response, request_context.model_request_parameters)

        async def wrap_tool_execute(
            self, ctx: Any, *, call: Any, tool_def: Any, args: Any, handler: Any
        ) -> Any:
            if tool_def.name != RUN_CODE:
                return await handler(args)
            user = current_user_id.get()
            lock = _RUN_CODE_LOCKS.setdefault(user, asyncio.Lock())
            async with lock:
                # The sandbox's failure arrives as the retry the model reads.
                try:
                    return await handler(args)
                except ToolRetryError as retry:
                    told = retry.tool_retry.content
                    hint = native_write_hint(str(retry), granted)
                    if hint is not None and isinstance(told, str):
                        retry.tool_retry.content = f"{told}\n\n{hint}"
                    raise

    return _RunCodeGuard()
