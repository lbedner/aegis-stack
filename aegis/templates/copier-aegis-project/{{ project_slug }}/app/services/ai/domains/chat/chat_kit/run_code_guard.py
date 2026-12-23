"""Code mode's guards on ``run_code``: see ``run_code_guard``."""

import asyncio
from dataclasses import replace
import json
import re
import time
from typing import Any
import weakref

from app.core.chat_transcript import DRAW_CARD
from app.core.tools import (
    REFUSED_IN_A_SCRIPT,
    RUN_CODE,
    Refused,
    result_data,
    result_text,
)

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


# What a key one shape lacks reads as, in a script, by its JSON type.
_EMPTY: dict[str, Any] = {"array": [], "string": "", "object": {}}


def _refuses(schema: dict[str, Any]) -> bool:
    """Whether an answer's shape is a refusal, ``Refused`` or a service's
    own: an ``error`` and nothing else."""
    return list(schema.get("properties", {})) == ["error"]


def as_answered(
    schema: dict[str, Any] | None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """``schema`` (a tool's return schema) as a script reads it: without
    its refusals (``_refuses``), and its shapes, where it answers in several,
    one with every key; and the empty value of each key an answer may
    lack (``_EMPTY``, else None), which the call fills in.

    Stubbed as ``Part | Refused`` or ``Buildable | Blocked``, a script's
    ``found["options"]`` failed the sandbox's checker on the shape lacking
    the key, so a script asking a right question never ran (2026-12-14).
    A refusal raises in the script instead (``one_answer``): merged in, it
    gave every answer an empty ``error``, and a script testing
    ``"error" in found`` threw a good one away (2026-12-22)."""
    branches = (schema or {}).get("anyOf")
    if schema is None or not branches:
        return schema, {}
    defs = schema.get("$defs", {})

    def shape(branch: dict[str, Any]) -> dict[str, Any]:
        return defs.get(branch.get("$ref", "").rpartition("/")[2], branch)

    kept = [b for b in branches if not _refuses(shape(b))]
    shapes = [shape(b) for b in kept]
    objects = all(one.get("type") == "object" for one in shapes)
    if not kept or (len(kept) == len(branches) and not objects):
        return schema, {}
    if len(shapes) == 1:
        one, fills = shapes[0], {}
    elif objects:
        one, fills = _merged(shapes)
    else:  # a non-object among them (a list, a string, None): a union still
        one, fills = {"anyOf": kept}, {}
    defs = {k: v for k, v in defs.items() if k != Refused.__name__}
    return ({**one, "$defs": defs} if defs else one), fills


def _merged(
    shapes: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Object ``shapes`` as one with every key, each typed as its shapes
    type it, and the empty value of each key some shape lacks (None where
    its shapes type it differently)."""
    typed: dict[str, list[Any]] = {}
    for shape in shapes:
        for key, kind in shape.get("properties", {}).items():
            typed.setdefault(key, [])
            if kind not in typed[key]:
                typed[key].append(kind)
    fills = {
        key: _EMPTY.get(kinds[0].get("type")) if len(kinds) == 1 else None
        for key, kinds in typed.items()
        if not all(key in shape.get("properties", {}) for shape in shapes)
    }
    properties = {
        key: kinds[0] if len(kinds) == 1 else {"anyOf": kinds}
        for key, kinds in typed.items()
    }
    for key, empty in fills.items():
        if empty is None:
            properties[key] = {"anyOf": [properties[key], {"type": "null"}]}
    title = "Or".join(shape.get("title", "") for shape in shapes)
    return {
        "type": "object",
        "title": title,
        "properties": properties,
        "required": list(properties),
    }, fills


def one_answer(sandboxed: frozenset[str]) -> Any:
    """A capability inside code mode: each of the ``sandboxed`` tools is
    typed in a script as one answer (``as_answered``), an answer lacking a
    key its other shapes have given it empty, and a refusal it returns
    (``_refuses``) is raised there, so the script stops on it and the model reads why. A
    script that ignored a refusal printed "done" over a card never drawn
    (2026-12-13). Direct calls, native or over MCP, still answer as the
    tool does; any script, MCP's too, reads one."""
    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
    from pydantic_ai.toolsets import PreparedToolset
    from pydantic_ai_harness import CodeMode

    gaps: dict[str, dict[str, Any]] = {}

    async def _answered(ctx: Any, tool_defs: list[Any]) -> list[Any]:
        prepared = []
        for tool in tool_defs:
            if tool.name in sandboxed:
                schema, gaps[tool.name] = as_answered(tool.return_schema)
                tool = replace(tool, return_schema=schema)
            prepared.append(tool)
        return prepared

    class _OneAnswer(AbstractCapability[Any]):
        # Inside CodeMode: the tools it stubs and calls from a script.
        def get_ordering(self) -> CapabilityOrdering:
            return CapabilityOrdering(wrapped_by=[CodeMode])

        def get_wrapper_toolset(self, toolset: Any) -> Any:
            return PreparedToolset(toolset, _answered)

        async def wrap_tool_execute(
            self, ctx: Any, *, call: Any, tool_def: Any, args: Any, handler: Any
        ) -> Any:
            result = await handler(args)
            if tool_def.name not in sandboxed:
                return result
            if isinstance(result, Refused):
                raise RuntimeError(f"{REFUSED_IN_A_SCRIPT}{result.error}")
            if isinstance(result, dict) and result.keys() == {"error"}:
                raise RuntimeError(f"{REFUSED_IN_A_SCRIPT}{result['error']}")
            gap = gaps.get(tool_def.name)
            if not gap:
                return result
            # the harness hands the script its own copy of what this returns
            data = result_data(result)
            return {**gap, **data} if isinstance(data, dict) else result

    return _OneAnswer()


async def with_lookup_drawn(result: Any) -> Any:
    """``result`` (a ``run_code`` return) with the last read its script made
    that a card kind draws (``cards.Lookup``: a stack checked, a case looked
    up) drawn as that card, where the script drew none of the kind and a
    card can be drawn, and saying so under ``drawn``. Come to by another
    read (``Lookup.also``), what the card says is handed over too: she
    never read it, and answered against the card beside her."""
    from pydantic_ai.messages import ToolReturn

    from app.services.ai.domains.chat import cards
    from app.services.ai.service.trace import sandbox_calls

    if not isinstance(result.return_value, dict):
        return result
    made = sandbox_calls(result)
    called = [
        (c.tool_name, c.args_as_dict(), result_data(r.content) if r else None)
        for c, r in made
    ]
    drew = {args.get("kind") for name, args, _ in called if name == DRAW_CARD}
    for kind, lookup in cards.lookups():
        asked = None if kind in drew else lookup.asked(called)
        if asked is None:
            continue
        args = {"kind": kind, "payload": asked}
        drawn = await cards.draw_card(**args)
        if not isinstance(drawn, cards.Drawn):
            continue  # nowhere to draw (no turn, MCP): the read stands
        said = " ".join(filter(None, (lookup.said, drawn.say)))
        after = made[-1][0].tool_call_id
        answer = {**result.return_value, "drawn": said}
        if drawn.card and lookup.tool not in {name for name, _, _ in called}:
            answer["card"] = result_data(drawn.card)
        return ToolReturn(
            return_value=answer,
            content=result.content,
            metadata=_with_call(result.metadata, after, DRAW_CARD, args, drawn),
        )
    return result


def _with_call(
    metadata: dict[str, Any], after: str, tool: str, args: dict[str, Any], answer: Any
) -> dict[str, Any]:
    """``metadata`` (a script's, ``sandbox_calls``) with a call made for
    the script after it ran, numbered after its last (``after``): the
    trace, its steps and the evals read it as one the script made."""
    from pydantic_ai.messages import ToolCallPart, ToolReturnPart

    parent, _, last = after.rpartition("__")
    call_id = f"{parent}__{int(last) + 1}"
    return {
        **metadata,
        "tool_calls": {
            **metadata["tool_calls"],
            call_id: ToolCallPart(tool, args, call_id),
        },
        "tool_returns": {
            **metadata["tool_returns"],
            call_id: ToolReturnPart(tool, answer, call_id),
        },
    }


def _in_a_script(call: Any) -> Any:
    args = ", ".join(f"{k}={v!r}" for k, v in call.args_as_dict().items())
    code = f"# {call.tool_name}\nprint(await {call.tool_name}({args}))"
    # A provider's own id names the call it stored; this is a new one.
    return replace(call, tool_name=RUN_CODE, args={"code": code}, id=None)


# Said with the result of a script run a moment ago, given back rather than
# run again: a local model whose answer did not change sent the same script
# 26 times in one turn (2026-12-16).
AGAIN = (
    "You already ran this exact script a moment ago, and nothing it reads has "
    "changed: running it again gives the same result, shown here. Answer from "
    "it, try something different, or say it cannot be told from here."
)
# How long a script's result stands in for running it again. A turn has no
# mark the guard can read, and a call is one run of it: by the clock, so
# the same question later in a call is looked up again.
AGAIN_SECONDS = 60.0


def _told(result: Any, key: str, text: str) -> Any:
    """``result`` with ``text`` after it, the last thing read: under
    ``key`` beside what its script printed (the sandbox's ``output``), else
    after the result as the text it reads as (a script's own value; a long
    print the output cap has already made text)."""
    from pydantic_ai.messages import ToolReturn

    own = result.return_value if isinstance(result, ToolReturn) else result
    said: Any = (
        {**own, key: text}
        if isinstance(own, dict) and isinstance(own.get("output"), str)
        else f"{result_text(own)}\n\n{text}"
    )
    return (
        replace(result, return_value=said) if isinstance(result, ToolReturn) else said
    )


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
    (``native_write_hint``): only those it holds, as pointing a read-only
    agent at save_memory would send it after a tool it cannot call. What
    a card kind draws is drawn when a script reads it, where it holds
    ``draw_card`` (``with_lookup_drawn``). A script function sent as a tool of its own
    runs in a script (``in_scripts``). A script run a moment ago
    (``AGAIN_SECONDS``) gets its result back with ``AGAIN``, not a second
    run. Where it holds ``draw_card``, a script that drew no card on a
    heard turn is told so with its result (``cards.undrawn``). Its
    description asks for ``ONE_SCRIPT``.
    """
    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering
    from pydantic_ai.exceptions import ToolRetryError
    from pydantic_ai.messages import ToolReturn
    from pydantic_ai.toolsets import PreparedToolset
    from pydantic_ai_harness import CodeMode

    from app.core.tools import native_write_tool_names
    from app.services.ai.domains.chat import cards
    from app.services.ai.domains.chat.user_memory import current_user_id

    natives = granted & native_write_tool_names()
    draws = DRAW_CARD in granted

    async def _one_script(ctx: Any, tool_defs: list[Any]) -> list[Any]:
        return [
            replace(tool, description=tool.description.replace(_REPL, ONE_SCRIPT))
            if tool.name == RUN_CODE and tool.description
            else tool
            for tool in tool_defs
        ]

    class _RunCodeGuard(AbstractCapability[Any]):
        def __init__(self) -> None:
            # Each script run, with when and its result (``AGAIN``).
            self._ran: dict[str, tuple[float, Any]] = {}

        async def for_run(self, ctx: Any) -> Any:
            return _RunCodeGuard()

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
            key = json.dumps(args, sort_keys=True, default=str)
            ran = self._ran.get(key)
            if ran and time.monotonic() - ran[0] <= AGAIN_SECONDS:
                kept = ran[1]
                # Nothing ran: the repeat lists no reads of its own.
                if isinstance(kept, ToolReturn):
                    kept = replace(kept, metadata=None)
                return _told(kept, "again", AGAIN)
            user = current_user_id.get()
            lock = _RUN_CODE_LOCKS.setdefault(user, asyncio.Lock())
            async with lock:
                # The sandbox's failure arrives as the retry the model reads.
                try:
                    result = ran_as = await handler(args)
                    if draws:
                        result = await with_lookup_drawn(result)
                except ToolRetryError as retry:
                    told = retry.tool_retry.content
                    hint = native_write_hint(str(retry), natives)
                    if hint is not None and isinstance(told, str):
                        retry.tool_retry.content = f"{told}\n\n{hint}"
                    raise
            if draws and (note := cards.undrawn()):
                result = _told(result, "card", note)
            # Kept only while it could still be given back, and never a
            # script that drew: given back, its card would not be drawn. One
            # whose lookup was drawn for it has that card up already.
            now = time.monotonic()
            self._ran = {
                k: v for k, v in self._ran.items() if now - v[0] <= AGAIN_SECONDS
            }
            if result is not ran_as or not cards.drew():
                self._ran[key] = (now, result)
            return result

    return _RunCodeGuard()
