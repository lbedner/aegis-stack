"""Agent registry admin operations (list, activate/deactivate).

The read/write surface behind the dashboard agents tab, the API and the
CLI. Writes invalidate the agent loader's warm cache so the next chat
request sees the change, and every change to a system prompt is recorded
(``AgentPromptChange``): the row is the only source of an agent's prompt,
and code only seeds it.
"""

from typing import Any

from sqlmodel import Session
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_session
from app.core.log import logger
from app.services.ai.domains.chat import queries
from app.services.ai.domains.chat.agent_loader import invalidate_agent_cache
from app.services.ai.domains.chat.prompts import ANSWER_LENGTHS
from app.services.ai.domains.llm import queries as catalog
from app.services.ai.domains.llm.llm_service import check_model
from app.services.ai.models.agents import Agent, AgentPromptChange
from app.services.ai.models.llm import LargeLanguageModel


class AgentNotFoundError(ValueError):
    """Raised when an operation targets a slug with no agent row."""


class InvalidAgentUpdateError(ValueError):
    """Raised when an agent update violates the field invariants."""


# Fields the admin surfaces may edit. Slug is identity; grants (tools,
# modules, KBs) have their own management paths.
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
    }
)


# Editable fields whose columns reject NULL; description/category/model_id
# stay nullable (model_id None = follow the active default). ``model_id``
# is the catalog's name for the model, kept as its row (``Agent.llm``).
_NON_NULLABLE_FIELDS = frozenset(
    {
        "name",
        "temperature",
        "max_tokens",
        "system_prompt",
        "is_active",
        "code_mode",
        "answer_length",
        "call_length",
    }
)


def seed_agent(session: Session, definition: dict[str, Any]) -> None:
    """Add an agent from its seed definition, with the seed as its first
    recorded prompt. The caller commits."""
    agent = Agent(**definition)
    session.add(agent)
    session.flush()
    assert agent.id is not None
    session.add(
        AgentPromptChange(
            agent_id=agent.id, system_prompt=agent.system_prompt, source="seed"
        )
    )


def _validate_changes(changes: dict[str, Any]) -> None:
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
    for length in ("answer_length", "call_length"):
        if length in changes and changes[length] not in ANSWER_LENGTHS:
            raise InvalidAgentUpdateError(
                f"{length} must be one of {', '.join(ANSWER_LENGTHS)}"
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
    """Apply editable-field changes and invalidate the cached config. A
    new system prompt is recorded with ``source`` and ``note``."""
    if session is None:
        async with get_async_session() as owned_session:
            return await update_agent(
                slug, changes, session=owned_session, source=source, note=note
            )

    _validate_changes(changes)
    agent = await queries.agent_by_slug(session, slug)
    if agent is None or agent.id is None:
        raise AgentNotFoundError(f"Agent '{slug}' not found")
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
    session.add(agent)
    await session.commit()
    invalidate_agent_cache(slug)
    logger.info("Agent updated", agent_slug=slug, fields=sorted(changes))
    # Commit expires the instance; re-select (tools eager) so callers can
    # serialize without triggering sync lazy-loads in async land.
    refreshed = await queries.agent_by_slug(session, slug)
    if refreshed is None:
        raise AgentNotFoundError(f"Agent '{slug}' vanished after update")
    return refreshed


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
