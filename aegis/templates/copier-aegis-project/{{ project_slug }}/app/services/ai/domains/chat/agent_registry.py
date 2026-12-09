"""Agent registry admin operations (list, activate/deactivate).

The read/write surface behind the dashboard agents tab, the API and the
CLI. Every write stamps the agent's ``updated_at``, which empties the
agent loader's warm cache in every process on its next resolve, and every
change to a system prompt is recorded
(``AgentPromptChange``): the row is the only source of an agent's prompt,
and code only seeds it.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel
from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.core.figures import FIGURES
from app.core.log import logger
from app.core.time import utcnow
from app.services.ai.domains.chat import queries
from app.services.ai.domains.llm import queries as catalog
from app.services.ai.domains.llm.llm_service import check_model
from app.services.ai.models.agents import Agent, AgentPromptChange, Tool
from app.services.ai.models.llm import LargeLanguageModel


class AgentNotFoundError(ValueError):
    """Raised when an operation targets a slug with no agent row."""


class InvalidAgentUpdateError(ValueError):
    """Raised when an agent update violates the field invariants."""


# Fields the admin surfaces may edit. Slug is identity. Grants are the
# names of its tools and context modules, each one a row; knowledge bases
# have no table to name one by.
EDITABLE_FIELDS = frozenset(
    {
        "name",
        "description",
        "category",
        "model_id",
        "temperature",
        "max_tokens",
        "system_prompt",
        "is_active",
        "code_mode",
        "answer_length",
        "call_length",
        "tools",
        "context_modules",
    }
)


# Editable fields whose columns reject NULL: all but these (model_id None =
# follow the active default). ``model_id`` is the catalog's name for the
# model, kept as its row (``Agent.llm``).
_NON_NULLABLE_FIELDS = EDITABLE_FIELDS - {"description", "category", "model_id"}


def seed_agent(
    session: Session, definition: dict[str, Any], tool_rows: Mapping[str, Tool]
) -> None:
    """Add an agent from its seed definition, with the seed as its first
    recorded prompt and the tools it names (``tools``) granted from
    ``tool_rows``: once, here. After that its grants are its rows, never
    put back by a boot; a tool or module new to a seed reaches an existing
    agent when it first appears in the install (``grant_new``). A tool
    with no row (not registered here) is skipped with a warning, so the
    tool rows are seeded first. The caller commits."""
    fields = dict(definition)
    named = fields.pop("tools", [])
    agent = Agent(**fields)
    for name in named:
        if name in tool_rows:
            agent.tools.append(tool_rows[name])
        else:
            logger.warning(f"Tool row missing, not granted to {agent.slug}: {name}")
    session.add(agent)
    session.flush()
    assert agent.id is not None
    session.add(
        AgentPromptChange(
            agent_id=agent.id, system_prompt=agent.system_prompt, source="seed"
        )
    )


def grant_new(
    agents: Iterable[Agent],
    definitions: Sequence[dict[str, Any]],
    tools: Sequence[Tool],
    modules: Sequence[str],
) -> None:
    """Grant ``tools`` and ``modules``, new to this install, to every agent
    of ``agents`` (their tools loaded) whose seed definition names them,
    existing agents included, each one granted stamped edited: a grant is seeded once, when the thing granted
    first appears (``aegis add``, a plugin, an update). One that was here
    before is never granted again, so a grant taken off stays off. The
    caller commits."""
    named = {definition["slug"]: definition for definition in definitions}
    for agent in agents:
        definition = named.get(agent.slug, {})
        held = {tool.name for tool in agent.tools}
        wanted = set(definition.get("tools", [])) - held
        new_tools = [tool for tool in tools if tool.name in wanted]
        listed = definition.get("context_modules", [])
        new_modules = [
            m for m in modules if m in listed and m not in agent.context_modules
        ]
        if not (new_tools or new_modules):
            continue
        agent.tools.extend(new_tools)
        agent.context_modules = [*agent.context_modules, *new_modules]
        agent.updated_at = utcnow()


# An agent's two lengths, each a key of ``answer_length``.
LENGTH_FIELDS = frozenset({"answer_length", "call_length"})


def _validate_changes(changes: dict[str, Any], levels: list[str]) -> None:
    unknown = set(changes) - EDITABLE_FIELDS
    if unknown:
        raise InvalidAgentUpdateError(f"Unknown agent fields: {sorted(unknown)}")
    null_fields = sorted(
        field
        for field in _NON_NULLABLE_FIELDS
        if field in changes and changes[field] is None
    )
    if null_fields:
        raise InvalidAgentUpdateError(
            f"Fields cannot be null: {', '.join(null_fields)}"
        )
    if "name" in changes and not str(changes["name"]).strip():
        raise InvalidAgentUpdateError("Agent name cannot be empty")
    if "system_prompt" in changes and not str(changes["system_prompt"]).strip():
        raise InvalidAgentUpdateError("System prompt cannot be empty")
    if "temperature" in changes:
        temperature = float(changes["temperature"])
        if not 0.0 <= temperature <= 2.0:
            raise InvalidAgentUpdateError("temperature must be between 0.0 and 2.0")
    if "max_tokens" in changes and int(changes["max_tokens"]) <= 0:
        raise InvalidAgentUpdateError("max_tokens must be positive")
    for length in LENGTH_FIELDS:
        if length in changes and changes[length] not in levels:
            raise InvalidAgentUpdateError(
                f"{length} must be one of {', '.join(levels)}"
            )


async def _picked(
    session: AsyncSession, model_id: str | None
) -> LargeLanguageModel | None:
    """The catalog row ``model_id`` names, checked as ``llm use`` checks
    the active model (``check_model``: a chat model whose provider can be
    called); None for the active model. InvalidAgentUpdateError, saying
    why, for one that cannot answer or that the catalog does not list."""
    if model_id is None:
        return None
    checked = await check_model(session, model_id)
    model = (
        await catalog.llm_with_vendor(session, model_id) if checked.success else None
    )
    if model is None:
        raise InvalidAgentUpdateError(
            checked.message or f"Model '{model_id}' is not in the catalog"
        )
    return model


class Grantable(BaseModel):
    """What an agent can be granted: every tool's name, and every context
    module as (slug, name), in priority order: what the drawer offers."""

    model_config = FIGURES

    tools: list[str]
    modules: list[tuple[str, str]]


async def grantable(session: AsyncSession) -> Grantable:
    """What an agent can be granted, read now."""
    return Grantable(
        tools=sorted(await queries.tools_by_name(session)),
        modules=await queries.module_choices(session),
    )


async def _granted_tools(
    session: AsyncSession, agent: Agent, changes: dict[str, Any]
) -> list[Tool] | None:
    """The rows of the tools ``changes`` grants (None when it names no
    tools), each tool and module it names checked: only a name the agent
    does not hold is looked up; one with no row is refused, as it would
    grant nothing, silently."""
    tools = changes.get("tools", [])
    modules = changes.get("context_modules", [])
    rows = {tool.name: tool for tool in agent.tools}
    if set(tools) - rows.keys():
        rows = await queries.tools_by_name(session)
    slugs = set(agent.context_modules)
    if set(modules) - slugs:
        slugs |= {slug for slug, _ in await queries.module_choices(session)}
    _known("tool", tools, rows.keys())
    _known("context module", modules, slugs)
    return [rows[name] for name in tools] if "tools" in changes else None


def _known(kind: str, names: list[str], known: Collection[str]) -> None:
    if unknown := sorted(set(names) - set(known)):
        raise InvalidAgentUpdateError(f"No such {kind}: {', '.join(unknown)}")


async def list_agents(*, session: AsyncSession | None = None) -> list[Agent]:
    """All agents, tools eager-loaded, ordered by slug."""
    if session is None:
        async with get_async_session() as owned_session:
            return await list_agents(session=owned_session)
    return list(await queries.all_agents(session))


async def update_agent(
    slug: str,
    changes: dict[str, Any],
    *,
    session: AsyncSession | None = None,
    source: str = "dashboard",
    note: str | None = None,
) -> Agent:
    """Apply editable-field changes, stamped edited. A new system prompt
    is recorded with ``source`` and ``note``."""
    if session is None:
        async with get_async_session() as owned_session:
            return await update_agent(
                slug, changes, session=owned_session, source=source, note=note
            )

    return await _apply(session, await _agent(session, slug), changes, source, note)


async def grant_agent(
    slug: str,
    *,
    tools: Sequence[str] = (),
    context_modules: Sequence[str] = (),
    revoke: bool = False,
    session: AsyncSession,
    source: str = "dashboard",
) -> Agent:
    """Give agent ``slug`` the ``tools`` and ``context_modules`` named, or
    take them off it (``revoke``); what else it holds stays. Read and
    written in the one ``session``, so an edit made meanwhile is not
    undone."""
    agent = await _agent(session, slug)
    held = {
        "tools": [tool.name for tool in agent.tools],
        "context_modules": list(agent.context_modules),
    }
    named = {"tools": tools, "context_modules": context_modules}
    changes = {
        field: [name for name in held[field] if name not in names]
        if revoke
        else [*held[field], *(name for name in names if name not in held[field])]
        for field, names in named.items()
        if names
    }
    return await _apply(session, agent, changes, source, None)


async def _agent(session: AsyncSession, slug: str) -> Agent:
    agent = await queries.agent_by_slug(session, slug)
    if agent is None or agent.id is None:
        raise AgentNotFoundError(f"Agent '{slug}' not found")
    return agent


async def _apply(
    session: AsyncSession,
    agent: Agent,
    changes: dict[str, Any],
    source: str,
    note: str | None,
) -> Agent:
    """``changes`` checked and saved on ``agent``, stamped edited (its
    cached config dropped); the row read back."""
    slug = agent.slug
    # Only an edit to a length reads what levels there are.
    asked = LENGTH_FIELDS & changes.keys()
    _validate_changes(changes, await queries.answer_levels(session) if asked else [])
    if (granted := await _granted_tools(session, agent, changes)) is not None:
        changes = changes | {"tools": granted}
    assert agent.id is not None
    prompt = changes.get("system_prompt")
    if prompt is not None and prompt != agent.system_prompt:
        session.add(
            AgentPromptChange(
                agent_id=agent.id, system_prompt=prompt, source=source, note=note
            )
        )
    fields = dict(changes)
    if "model_id" in fields:
        agent.llm = await _picked(session, fields.pop("model_id"))
    for field, value in fields.items():
        setattr(agent, field, value)
    agent.updated_at = utcnow()
    session.add(agent)
    await session.commit()
    logger.info("Agent updated", agent_slug=slug, fields=sorted(changes))
    # Commit expires the instance; re-select (tools eager) so callers can
    # serialize without triggering sync lazy-loads in async land.
    refreshed = await queries.agent_by_slug(session, slug)
    if refreshed is None:
        raise AgentNotFoundError(f"Agent '{slug}' vanished after update")
    return refreshed


async def take_module_off_agents(session: AsyncSession, slug: str) -> None:
    """Context module ``slug`` taken off every agent that has it, each one
    stamped edited: its grants never name a module there is not. The
    caller commits, with the module's delete."""
    for agent in await queries.agent_rows(session):
        if slug in agent.context_modules:
            agent.context_modules = [
                held for held in agent.context_modules if held != slug
            ]
            agent.updated_at = utcnow()
            session.add(agent)


async def prompt_history(
    slug: str, *, session: AsyncSession | None = None
) -> list[AgentPromptChange]:
    """Every recorded change to an agent's system prompt, newest first."""
    if session is None:
        async with get_async_session() as owned_session:
            return await prompt_history(slug, session=owned_session)
    agent = await queries.agent_by_slug(session, slug)
    if agent is None or agent.id is None:
        raise AgentNotFoundError(f"Agent '{slug}' not found")
    return list(await queries.prompt_changes(session, agent.id))


async def set_agent_active(
    slug: str,
    active: bool,
    *,
    session: AsyncSession | None = None,
) -> Agent:
    """Flip an agent's active flag (thin wrapper over update_agent)."""
    return await update_agent(slug, {"is_active": active}, session=session)


def serialize_agent(agent: Agent) -> dict[str, Any]:
    """API/UI shape for one agent row."""
    return {
        "slug": agent.slug,
        "name": agent.name,
        "description": agent.description,
        "category": agent.category,
        "model_id": agent.model_id,
        "temperature": agent.temperature,
        "max_tokens": agent.max_tokens,
        "system_prompt": agent.system_prompt,
        "is_active": agent.is_active,
        "code_mode": agent.code_mode,
        "answer_length": agent.answer_length,
        "call_length": agent.call_length,
        "extends": agent.extends,
        "tools": [tool.name for tool in agent.tools],
        "context_modules": list(agent.context_modules),
        "knowledge_base_ids": list(agent.knowledge_base_ids),
    }
