"""Who runs on each local inference engine: the agents whose model one
serves, the voice that speaks or listens through one (with the voice
domain, ``voice/engine_use``), and the knowledge base that embeds through
one (with RAG, ``rag.config.embeds_on``). Agents own their model, so the AI service
answers, and the inference component's overview (Overseer > Inference, the
``inference status`` command and its API) reads it through the facade."""

from collections.abc import Collection, Mapping

from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.core.discovery import optional
from app.core.figures import FIGURES
from app.services.ai.domains.chat.agent_loader import provider_of
from app.services.ai.models.agents import Agent

from . import queries

VOICE = "app.services.ai.domains.voice.engine_use"
RAG = "app.services.rag.config"
KNOWLEDGE = "Knowledge"


class EngineUse(BaseModel):
    """One thing that runs on an engine: ``engine`` is the engine's id (its
    ``inference[...]`` name, or the speech, mlx-audio, hearing or
    embeddings server's slug)."""

    model_config = FIGURES

    engine: str
    by: str


class EngineUsers(BaseModel):
    """Everything that runs on an engine."""

    model_config = FIGURES

    uses: list[EngineUse] = Field(default_factory=list)


def engine_of(agent: Agent, served: Mapping[str, Collection[str]]) -> str | None:
    """The engine an agent runs on: the provider serving its pinned model
    (``provider_of``), or, unpinned, the active one, where that is an
    engine here."""
    if agent.llm is None:
        provider = settings.AI_PROVIDER
    else:
        pinned = provider_of(agent)
        provider = pinned.value if pinned else None
    return provider if provider in served else None


async def engine_users(
    session: AsyncSession, served: Mapping[str, Collection[str]]
) -> EngineUsers:
    """Each active agent on the engine that runs its model (``served``: each
    text engine's id, and the models it has), then the voice and the
    knowledge base."""
    uses = [
        EngineUse(engine=engine, by=agent.name)
        for agent in await queries.active_agents(session)
        if (engine := engine_of(agent, served))
    ]
    if voice := optional(VOICE):
        uses += await voice.voice_uses(session)
    rag = optional(RAG)
    if rag and (engine := rag.embeds_on(settings)):
        uses.append(EngineUse(engine=engine, by=KNOWLEDGE))
    return EngineUsers(uses=uses)
