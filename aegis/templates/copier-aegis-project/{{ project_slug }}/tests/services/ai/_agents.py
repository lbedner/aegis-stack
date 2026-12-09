"""An agent row for a test: ``slug``, named after it, the rest given."""

from sqlmodel.ext.asyncio.session import AsyncSession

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
