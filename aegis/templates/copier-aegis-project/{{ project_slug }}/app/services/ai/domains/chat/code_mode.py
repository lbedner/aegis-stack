"""How a script is written in the sandbox, for an agent in code mode.

Code mode puts an agent's reads inside ``run_code`` (``agent_capabilities``):
it writes one script that calls them, computes, and prints only what the
answer needs. The sandbox is Monty, a strict Python subset, so the rules
it breaks on ride the setting, not a persona: added to the prompt while
code mode is on, whatever the agent's own prompt says.
"""

import textwrap

from app.services.ai.domains.chat.prompts import sections

HEADING = "## SANDBOX RULES"

# The one complete script the rules show: what a first script copies, so
# it must pass the type check a first script is held to, and open with the
# comment a viewer sees of it (``steps.doing``).
EXAMPLE = """\
# Errors by page
found = await errors()
by_page = {}
for issue in found.get("issues", []):
    by_page[issue["page"]] = by_page.get(issue["page"], 0) + 1
print(by_page)"""

_RULES_HEAD = f"""\
{HEADING}

run_code is NOT a REPL. Every call carries a COMPLETE script - fetch,
compute, print - and a typical answer is exactly ONE run_code call
(a second run is only for when the first fails or genuinely surprises
you). Every call is another full model turn: six one-line calls is a
defect, not caution.

One complete script looks like:

{textwrap.indent(EXAMPLE, "    ")}

run_code executes Monty, a strict Python subset. Scripts that break these \
rules fail:

- Open every script with a `# comment` saying what it is for, in a few \
plain words: it is what the person watching sees of the step.
- If a run fails, FIX the script and resubmit it WHOLE - never fall back \
to line-at-a-time execution.

- Tools are async: call them with plain top-level `await`. Do not define a \
`main()` wrapper or call `asyncio.run` - top-level await already works.
- Everything is already async - just `await` each tool directly, one \
after another. You never need the `asyncio` MODULE (`gather`, `run`): \
the tools are millisecond reads, so concurrency saves nothing, and \
`asyncio.gather` without its import is this sandbox's most common crash.
- Never name a variable after a tool (`bills = (await bills())["bills"]`): \
the name then holds the data, and the next `await bills()` - in this run \
or a later one - crashes. Name the data for what it holds: `rows`, `found`.
- Show results ONLY by print()-ing plain data (strings, numbers, lists, \
dicts). Never end a script on a bare non-data expression such as \
`type(x)` - the tool report cannot carry it. `json.dumps` extras like \
`default=` are unsupported.
- A tool that answers in several shapes, picked by its arguments, is \
typed as one with every key: a key its answer lacks comes back empty \
(`""`, `[]`, `{{}}`) or None, so index it straight. Only one with a \
non-object among them (`A | list[B]`, `A | None`) is a union the checker \
rejects `found["node"]` on: read its keys with `.get` and a default of its kind; \
`if "node" in found:` and `isinstance(found, dict)` do not narrow it.
- A field that may be None, or left out, is read with `.get` and `or` an \
empty value of its kind before anything is called on it: \
`(item.get("schedule") or "").lower()`. \
A `.get` default only stands in for a missing key, so \
`item.get("schedule", "").lower()` is refused.
- The sandbox's checker does not know `hasattr`/`getattr`/`setattr`; \
use `isinstance(x, dict)` or `.get()` instead. If a script fails with \
a type error, REWRITE the flagged line - do not resubmit it.
- A small result (a node, an aggregate, a list of a few dozen items): \
print each item WHOLE, every field - a field you left out costs another \
run to fetch, and the one you skipped (`active`, `auth`, `schedule`) is \
often the answer. Pick fields only from a large result (hundreds of \
rows); oversized output gets truncated.
- The first script's output must be enough to answer: print beside the \
result whatever you would check next (a read's `total` or `note`, a row \
count), never confirm it in a second run.
- Asked about one thing (an account, a card, a payee), read every tool \
that knows it in that first script - its account, its bills, its \
transactions - not one tool a run."""

_PERSISTENT_VARS_RULE = (
    " A later run never fetches again what an earlier one fetched: "
    "its variables are still set."
)

_TOTAL_RULE = """\
- A total a tool returns (net worth, a month's spending) is the answer. \
Never recompute it or adjust it in another run with a figure from memory \
or the conversation; say that figure beside it instead."""

_DRAW_CARD_RULE = """\
- If `draw_card` is among your functions, end that same script with it, \
printing what it answers (its description shows how), from the figures \
that script fetched: \
decide the card before you run, never skip it, never draw in a later run."""

MCP_SANDBOX_RULES = f"{_RULES_HEAD}\n{_TOTAL_RULE}"

SANDBOX_RULES = (
    f"{_RULES_HEAD}{_PERSISTENT_VARS_RULE}\n{_TOTAL_RULE}\n{_DRAW_CARD_RULE}"
)


def with_sandbox_rules(prompt: str, *, code_mode: bool) -> str:
    """``prompt`` with the sandbox's rules after it while ``code_mode`` is
    on, once: a row seeded when they lived in its persona has that copy
    replaced (up to its next heading), so it never runs on old rules."""
    if not code_mode:
        return prompt
    if HEADING in prompt:
        kept = [text for key, text in sections(prompt) if key != HEADING.casefold()]
        prompt = "\n\n".join(kept)
    return f"{prompt.rstrip()}\n\n{SANDBOX_RULES}"
