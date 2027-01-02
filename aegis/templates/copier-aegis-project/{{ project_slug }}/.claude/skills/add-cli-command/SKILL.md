---
name: add-cli-command
description: Use when adding a command to this project's own CLI (the app CLI under app/cli/, not the aegis tool). Covers the command module, Typer registration, the async-def rule, and i18n strings.
---

# Add CLI command

The project ships a Typer CLI under `app/cli/`. Any module directly in
`app/cli/` that assigns a top-level `app = typer.Typer(...)` is discovered
automatically as a command group named after the file (underscores become
dashes), so you do not need to edit `app/cli/main.py`.

## When to use

Use when adding a subcommand to this project's CLI.

Do NOT use for HTTP routes (see the `add-api-endpoint` skill) or for background
or scheduled work.

## Files that change

- `app/cli/`: command modules live here; add `<name>.py` with a module
  docstring (its first line becomes the group's help text) and a top-level
  `app = typer.Typer(...)`.
- `app/i18n/locales/en.py`: add any user-facing strings as i18n keys (English
  only; other locales are a separate translation pass).

## Procedure

1. Write the failing test first under `tests/cli/`, invoking the command with
   `invoke` from `tests/_cli.py` (the Typer runner's own `invoke` never
   awaits an async command). Confirm it fails for the right reason.
2. Create the command module in `app/cli/` with a module docstring, a top-level
   `app = typer.Typer(...)`, and the command functions.
3. Commands that need async are `async def` with plain `await`. NEVER call
   `asyncio.run(...)` inside a command: `app/cli/main.py` runs Typer with
   `standalone_mode=False`, checks `inspect.iscoroutine` on the result, and
   owns the single `asyncio.run`. Exemplar: `app/cli/llm.py:reset`. A
   helper the command calls is `async def` too: an `asyncio.run` inside the
   running loop fails.
4. Route user-facing text through i18n keys in `app/i18n/locales/en.py`.
5. Run the gates and fix anything red.

## Gates

- `make check`: lint, typecheck, and test.

## Pitfalls

- `app/cli/main.py` finds project command modules by AST inspection for a
  top-level `app = typer.Typer(...)`; helper modules without a top-level
  `app` are ignored, and names already in `GROUPS` keep their built-in entry.
- Calling `asyncio.run(...)` inside a command fights the harness in
  `app/cli/main.py`, which already awaits a returned coroutine. Declare the
  command `async def` and `await` directly.
- Hardcoded user-facing strings bypass i18n; add a key in `en.py` instead.
