"""Who runs on each local inference engine (``chat/engine_users``): an agent
on the engine that serves its model, the voice on the server or the
in-app model it speaks and listens through."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.services.ai.domains.chat import engine_users as users
from tests.services.ai._agents import add_agent
from tests.services.ai._catalog import listed

SERVED = {"ollama": {"qwen2.5:7b", "llama3.1:8b"}}


@pytest.fixture(autouse=True)
def _no_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    """The agents alone; the voice's own tests cover it, and the knowledge
    base is asked below."""
    monkeypatch.setattr(users, "VOICE", "app.services.ai.domains.no_such_voice")
    monkeypatch.setattr(users, "RAG", "app.services.no_such_rag")


@pytest.mark.queryspy(allow_n_plus_one=True)  # a model and an agent each, in turn
@pytest.mark.parametrize(
    ("active", "found"),
    [
        ("ollama", [("ollama", "Coder"), ("ollama", "Helper")]),
        ("openai", [("ollama", "Coder")]),
    ],
)
async def test_an_agent_runs_on_the_engine_that_serves_its_model(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    active: str,
    found: list[tuple[str, str]],
) -> None:
    """Where its calls go (its model's serving org), not whichever engine
    happens to list a model of that name; unpinned, the active provider."""
    monkeypatch.setattr(settings, "AI_PROVIDER", active)
    llama = await listed(async_db_session, "llama3.1:8b", served_by="ollama")
    hosted = await listed(async_db_session, "qwen2.5:7b", served_by="openai")
    await add_agent(async_db_session, "coder", llm_id=llama.id)
    await add_agent(async_db_session, "hosted", llm_id=hosted.id)
    await add_agent(async_db_session, "helper")
    await add_agent(async_db_session, "resting", is_active=False)

    users_of = await users.engine_users(async_db_session, SERVED)

    assert sorted((use.engine, use.by) for use in users_of.uses) == found


async def test_the_knowledge_base_runs_on_the_engine_it_embeds_through(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Rag:
        @staticmethod
        def embeds_on(settings: object) -> str | None:
            return "embeddings"

    monkeypatch.setattr(
        users, "optional", lambda module: Rag if module == users.RAG else None
    )

    found = await users.engine_users(async_db_session, {})

    assert [(u.engine, u.by) for u in found.uses] == [("embeddings", "Knowledge")]
