---
name: add-agent-tool
description: Use when adding or changing an agent tool in the framework's templates (register_tool). Covers the shape rules and the framework-only files that change with a tool.
---

# Add agent tool (framework)

The shape and typing rules have one home, the skill generated projects get:
`aegis/templates/copier-aegis-project/{{ project_slug }}/.claude/skills/add-agent-tool/SKILL.md`.
Read it first: one tool per area with arguments choosing the answer, a full
answer per call, example questions in the docstring. This skill adds only what
the framework needs on top.

## When to use

Use when a template change adds a tool or a way of asking one.

Do NOT use inside a generated project; its own copy covers it.

## Files that change

Paths under `aegis/templates/copier-aegis-project/{{ project_slug }}/` unless
they start with `aegis/` or `tests/`.

- Tool: `app/services/<service>/tools.py`, and `aggregates.py` for counts.
- Grant: `app/services/<service>/domains/agents.py` (its tools, module and
  guide), joined in `app/services/ai/fixtures/__init__.py.jinja`.
- MCP: `MCP_TOOLS` in `app/core/config.py.jinja`.
- Tests: `tests/core/test_tools.py.jinja` (`EXPECTED_EFFECTS`), the tool's own
  test.
- Ownership: a new test file in the service's list in
  `aegis/core/services.py`.

## Procedure

1. Plan with the `plan-framework-change` skill.
2. Follow the generated-project skill's procedure, test first.
3. Copy each changed file into the live `my-app` and run its tests there.

## Gates

- In `my-app/`: the tool's test, `tests/core/test_tools.py`, and
  `patterns check --strict <changed paths>`.
- `uv run pytest tests/core tests/cli/test_generated_skills.py`.

## Pitfalls

- A tool granted in code but not named in the agent's context module goes
  unused.
- `app/services/system/tools.py` is near the size cap, so a new tool's
  function lives in its own module.
