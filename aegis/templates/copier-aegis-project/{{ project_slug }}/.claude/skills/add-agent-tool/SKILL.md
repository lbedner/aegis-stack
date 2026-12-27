---
name: add-agent-tool
description: Use when giving an agent (the chat, a voice call, an MCP client) something it can read or do, or changing a tool it already has. Covers the shape a tool should take, its typed answer, its docstring, registration and tests.
---

# Add agent tool

A tool is what a model calls to read or change the app. The model picks it
from its name and docstring alone, and every extra tool and every extra call
costs tokens and time, on a voice call most of all.

## When to use

Use when an agent should answer from this app's data, or act in it.

Do NOT use for counts and sums alone: those are an aggregate (step 1). Do NOT
use for an HTTP endpoint (see the `add-api-endpoint` skill).

## Shape first

1. **Look before adding.** Read the tools of the service
   (`app/services/<service>/tools.py`). A new question about the same data is
   a new argument on that tool, not a new tool.
2. **One tool per area, its arguments choosing the answer.** Asked with no
   arguments it says where things stand; an id, a name or a filter narrows.
   Never one tool per read (`list_x`, `get_x`, `search_x`).
3. **Answer many questions at once.** Return what the next questions would
   need (the counts beside the list, the names beside the ids, when it was
   last updated), so "what is left, and is it getting worse?" is one call.
4. **Accept what a person would say.** A name as well as an id; a refusal
   lists what there is, so the next call is right.
5. **Cut openly.** Cap a list and say in the answer that it was cut and how
   to narrow it.

## Files that change

- `app/services/<service>/tools.py`: the async function and its
  `register_tool` call; a service's `tools.py` is found on disk.
- `app/services/<service>/aggregates.py`: counts and sums, as `AGGREGATES`
  (`app/core/aggregates.py`), read through the one `aggregate` tool.
- `app/core/tools.py`: the registry; read it, do not edit it.
- `tests/core/test_tools.py`: every tool's effect, in `EXPECTED_EFFECTS`.
- `tests/services/`: the tool's own test.

## Procedure

1. Write the test: one case per way of asking, the refusal, and a cut list.
2. Return frozen Pydantic models with `model_config = FIGURES`
   (`app/core/figures.py`), never a dict or formatted text; a field that does
   not apply is `absent()`. A refusal is `Refused`.
3. Open the session inside the tool; read through the service, not through
   queries of the tool's own.
4. Write the docstring as what the model reads: what the tool knows, then one
   line per way of asking with an example call and the question it answers
   (`app/services/system/tools.py` shows the style).
5. Register with an `effect` (`read`, `proposes` or `writes`; undeclared is
   `writes`), `admin=True` where only an admin may see the data, and `doing`
   (what a watcher reads while it runs).
6. Grant it, with the AI service: an agent only uses a tool it was granted,
   and only well if told when (a context module, edited under Agents).

## Gates

`make check`.

## Pitfalls

- With a database, a query opens a transaction that lasts until a commit, and a
  model, a provider or an email waited on inside it keeps every other write
  waiting too. `await release_lock(session)` after the last query, before the
  wait; `patterns check --strict` refuses a new one that does not
  (`session.release-first`).
- A docstring that describes the code and not the questions leaves the model
  guessing which tool answers.
- A second tool over the same data splits the model's choice, and it often
  calls both.
- A tool that returns ids alone costs one more call for every name.
