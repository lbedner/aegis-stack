"""An agent for a test: ``slug``, named after it, the rest given. A row, or
the config a run is built from."""

from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.chat.agent_loader import AgentConfig
from app.services.ai.models.agents import Agent


async def add_agent(session: AsyncSession, slug: str, **fields: object) -> Agent:
    agent = Agent(
        **{"name": slug.title(), "system_prompt": "You are helpful.", **fields},  # type: ignore[arg-type]
        slug=slug,
    )
    session.add(agent)
    # Flushed, not committed: a commit expires the row, and reading it back
    # per agent is the N+1 this helper used to be.
    await session.flush()
    return agent


def agent_config(slug: str = "assistant", **fields: object) -> AgentConfig:
    base: dict[str, object] = {
        "name": slug.title(),
        "system_prompt": "You are helpful.",
        "model_id": None,
        "temperature": 0.3,
        "max_tokens": 256,
    }
    return AgentConfig(slug=slug, **base | fields)  # type: ignore[arg-type]
