"""Agent registry seed data.

Seeds the default ``assistant`` agent so a fresh project behaves exactly
like pre-registry chat: same system prompt, same sampling defaults. The
agent loader resolves this row on DB backends and falls back to the same
in-code definition on the memory backend, so this seed is the single DB
source of the default agent. Beside it, her voice (the row a call
answers as, extending hers), the ``sentiment`` agent the
scorer runs as and the ``summarizer`` the conversation fold runs as, so
their models are picked in Agents, and the app map, the
context module the default agent always has (``app_map``).
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy.orm import selectinload
from sqlmodel import Session, col, select

from app.core import discovery
from app.core.log import logger
from app.core.tools import get_tool, load_tools, registered_tool_names
from app.services.ai.domains.chat.agent_loader import (
    DEFAULT_AGENT_SLUG,
    VOICE_AGENT_SLUG,
    default_agent_config,
)
from app.services.ai.domains.chat.agent_registry import grant_new, seed_agent
from app.services.ai.domains.chat.builtin_fetchers import APP_MAP
from app.services.ai.domains.chat.prompts import SPOKEN_SECTION
from app.services.ai.domains.chat.sentiment import (
    SENTIMENT_AGENT_SLUG,
    SENTIMENT_MAX_TOKENS,
    SENTIMENT_SYSTEM_PROMPT,
    SENTIMENT_TEMPERATURE,
)
from app.services.ai.models.agents import Agent, ContextModule, Tool
from app.services.system.pattern_review import REVIEWER, reviewer_prompt

# The registry only holds tools whose module was imported, and seeding runs
# in processes that never build a chat agent (a CLI, a startup hook):
# without this the sync writes no rows and every later grant silently
# no-ops.
load_tools()

__all__ = [
    "DEFAULT_AGENT_SLUG",
    "VOICE_AGENT_SLUG",
    "NO_CHAT_GRANTS",
    "built_in_agents",
    "default_agent_definition",
    "load_agent_fixtures",
]


def seed_missing_modules(
    session: Session, definitions: list[dict[str, Any]]
) -> list[str]:
    """Seed each of ``definitions`` whose slug has no row yet, and say which
    slugs: an existing (possibly edited) row is never touched. The caller
    commits."""
    slugs = [definition["slug"] for definition in definitions]
    present = set(
        session.exec(
            select(ContextModule.slug).where(col(ContextModule.slug).in_(slugs))
        )
    )
    missing = [d for d in definitions if d["slug"] not in present]
    session.add_all(ContextModule(**definition) for definition in missing)
    return [definition["slug"] for definition in missing]


def app_map_module_definition() -> dict[str, Any]:
    """The seed row for the app map: no text of its own, its fetcher's."""
    return {
        "slug": APP_MAP,
        "name": "App map",
        "description": "What the app is, read from its code: its parts, "
        "tables and the changes to them",
        "category": "app",
        "fetch_function": APP_MAP,
        "context_key": APP_MAP,
        "priority": 10,
    }


def default_agent_definition(
    tools: Sequence[str] = (), modules: Sequence[str] = ()
) -> dict[str, Any]:
    """The seed row for the default agent.

    Built from the loader's in-code config so the DB source and the
    memory-mode fallback can never drift: same prompt, same sampling
    values (captured from settings at seed time).
    """
    config = default_agent_config()
    return {
        "slug": config.slug,
        "name": config.name,
        "description": "Default conversational agent",
        "category": "general",
        "system_prompt": config.system_prompt,
        "temperature": config.temperature,
        "max_tokens": config.max_tokens,
        "context_modules": [*config.context_modules, *modules],
        "knowledge_base_ids": list(config.knowledge_base_ids),
        "tools": [*config.tool_names, *tools],
        "is_active": True,
        "code_mode": config.code_mode,
    }


# No grant of its own: what an agent that extends another leaves empty to
# inherit, and what a batch agent goes without.
NO_GRANTS: dict[str, Any] = {
    "context_modules": [],
    "knowledge_base_ids": [],
    "tools": [],
}
# What a batch agent (sentiment, summarizer, reviewer, the eval judge)
# leaves off the chat's seed: no memory, knowledge, tools or code.
NO_CHAT_GRANTS: dict[str, Any] = NO_GRANTS | {"code_mode": False}


def voice_agent_definition() -> dict[str, Any]:
    """The seed row for the default agent heard on a call: it EXTENDS her,
    so her prompt, tools, modules and knowledge come from her row when it
    is resolved, and an edit there reaches both. The spoken section, the
    model, the sampling, code mode and its lengths are this row's own; its
    grants are left empty on purpose, to be inherited."""
    return default_agent_definition() | {
        "slug": VOICE_AGENT_SLUG,
        "name": "Assistant (voice)",
        "description": "The default agent, answering aloud on a call",
        "extends": DEFAULT_AGENT_SLUG,
        "system_prompt": SPOKEN_SECTION,
        **NO_GRANTS,
    }


def sentiment_agent_definition() -> dict[str, Any]:
    """The seed row for the batch sentiment scorer, shaped as the default
    agent's: the active model until someone picks a faster one, and no
    memory, knowledge or code of the chat's."""
    return default_agent_definition() | {
        "slug": SENTIMENT_AGENT_SLUG,
        "name": "Sentiment",
        "description": "Scores finished conversations (the sentiment job)",
        "category": "analysis",
        "system_prompt": SENTIMENT_SYSTEM_PROMPT,
        "temperature": SENTIMENT_TEMPERATURE,
        "max_tokens": SENTIMENT_MAX_TOKENS,
        **NO_CHAT_GRANTS,
    }


def summarizer_agent_definition() -> dict[str, Any]:
    """The seed row for the conversation fold (``summary.write_summary``),
    shaped as the default agent's: the active model until someone pins one,
    and no memory, knowledge or code of the chat's. Only where the fold is
    (the pydantic-ai chat)."""
    from app.services.ai.domains.chat.summary import SUMMARIZER, SUMMARY_PROMPT

    return default_agent_definition() | {
        "slug": SUMMARIZER,
        "name": "Summarizer",
        "description": "Folds a long conversation's older turns into its summary",
        "category": "analysis",
        "system_prompt": SUMMARY_PROMPT,
        **NO_CHAT_GRANTS,
    }


def reviewer_agent_definition() -> dict[str, Any]:
    """The seed row for Illiana reviewing a pull request (``patterns
    review``): her persona and the reviewing, the active model, and room
    for a note on each of fifty findings; no memory, knowledge or code."""
    return default_agent_definition() | {
        "slug": REVIEWER,
        "name": "Illiana, reviewing",
        "description": "Writes a pull request's review from its new findings",
        "category": "analysis",
        "system_prompt": reviewer_prompt(default_agent_config().system_prompt),
        "max_tokens": 8000,
        **NO_CHAT_GRANTS,
    }


def built_in_agents(
    tools: Sequence[str] = (), modules: Sequence[str] = ()
) -> list[dict[str, Any]]:
    """Every agent the AI service seeds, the default one granted another
    service's ``tools`` and ``modules`` too."""
    folds = discovery.present("app.services.ai.domains.chat.summary")
    return [
        default_agent_definition(tools, modules),
        voice_agent_definition(),
        sentiment_agent_definition(),
        *([summarizer_agent_definition()] if folds else []),
        reviewer_agent_definition(),
    ]


def seed_missing_agents(
    session: Session, definitions: list[dict[str, Any]], tool_rows: dict[str, Tool]
) -> int:
    """Seed each of ``definitions`` whose slug has no row yet, its tools
    granted from ``tool_rows`` (``seed_agent``), and say how many: an
    existing (possibly user-edited) row is never touched. The caller
    commits."""
    slugs = [definition["slug"] for definition in definitions]
    present = set(session.exec(select(Agent.slug).where(col(Agent.slug).in_(slugs))))
    missing = [d for d in definitions if d["slug"] not in present]
    for definition in missing:
        seed_agent(session, definition, tool_rows)
        logger.info(f"Seeded agent '{definition['slug']}'")
    return len(missing)


def load_agent_fixtures(
    session: Session,
    agents: Sequence[dict[str, Any]] = (),
    modules: Sequence[dict[str, Any]] = (),
    *,
    assistant_tools: Sequence[str] = (),
    assistant_modules: Sequence[str] = (),
) -> dict[str, int]:
    """Seed the tool rows, the built-in agents with ``agents`` (another
    service's) and ``modules``, the default agent granted
    ``assistant_tools`` and ``assistant_modules`` (another service's),
    skipping rows that already exist: one
    lookup each, and re-running against a seeded database adds nothing and
    never mutates an existing (possibly user-edited) row.

    Returns the counts of agents, tool rows and modules added.
    """
    # Every callable in the Python registry gets a ``tool`` row (by name),
    # before the agents: a new agent's seed grants its tools by these rows,
    # read once. Rows are never mutated or deleted here - a stale row
    # degrades to a skipped-name warning at resolve time.
    tool_rows = {tool.name: tool for tool in session.exec(select(Tool)).all()}
    new_tools = [
        Tool(name=name, description=entry.description if entry else None)
        for name in registered_tool_names()
        if name not in tool_rows
        for entry in [get_tool(name)]
    ]
    session.add_all(new_tools)
    tool_rows |= {tool.name: tool for tool in new_tools}
    if new_tools:
        logger.info(f"Seeded {len(new_tools)} tool row(s) from the registry")
    definitions = [*built_in_agents(assistant_tools, assistant_modules), *agents]
    added = seed_missing_agents(session, definitions, tool_rows)
    # The app map's row only when an agent is new: a re-seed with no other
    # modules looks nothing up.
    wanted = [*modules, *([app_map_module_definition()] if added else [])]
    new_modules = seed_missing_modules(session, wanted) if wanted else []
    if new_tools or new_modules:
        agents_now = session.exec(select(Agent).options(selectinload(Agent.tools)))  # type: ignore[arg-type]
        grant_new(agents_now.all(), definitions, new_tools, new_modules)
    if new_tools or added or new_modules:
        session.commit()
    return {"agents": added, "tools": len(new_tools), "modules": len(new_modules)}
