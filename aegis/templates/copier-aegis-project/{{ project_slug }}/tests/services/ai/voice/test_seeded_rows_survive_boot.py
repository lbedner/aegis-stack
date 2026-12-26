"""Seeded text and links have one home, their row: a row edited by hand
(an agent's prompt, tools and modules, an engine's instructions, a length,
a pronunciation, a delivery's text, a voice line) is as edited after every
startup hook runs again. Code seeds a row once, when it is missing."""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlmodel import SQLModel, col, delete, select, update

from app.components.backend.hooks import BackendHooks
from app.core.db import get_async_session
from app.services.ai.domains.chat import queries
from app.services.ai.domains.chat.agent_loader import DEFAULT_AGENT_SLUG
from app.services.ai.domains.chat.agent_registry import update_agent
from app.services.ai.domains.voice.live_engines import ENGINE_SEEDS, holds_calls
from app.services.ai.models.answer_length import AnswerLength
from app.services.ai.models.llm.large_language_model import LargeLanguageModel
from app.services.ai.models.voice import (
    LiveEngine,
    VoiceLine,
    VoicePace,
    VoicePronunciation,
    VoiceStyle,
)
from tests.services.ai._catalog import listed

MINE = "Mine, by hand."
# Each table of seeded text, and the column holding it.
TEXTS: list[tuple[type[SQLModel], str]] = [
    (AnswerLength, "text"),
    # Seeded where the project ships live calls.
    *([(LiveEngine, "instructions")] if holds_calls() else []),
    (VoicePronunciation, "say"),
    (VoicePace, "text"),
    (VoiceStyle, "affect"),
    (VoiceLine, "text"),
]
ENGINE = ENGINE_SEEDS[0]


async def _boot() -> None:
    """Every startup hook, as the app's lifespan runs them, then the
    shutdown hooks, so nothing a hook started outlives the test."""
    hooks = BackendHooks()
    await hooks.discover_lifespan_hooks()
    await hooks.execute_startup_hooks()
    await hooks.execute_shutdown_hooks()


async def _first_keys() -> dict[type[SQLModel], str]:
    """The first row's key in each table of seeded text."""
    async with get_async_session() as session:
        return {
            model: (
                await session.exec(select(model.key).order_by(model.key))  # type: ignore[attr-defined]
            ).first()
            for model, _ in TEXTS
        }


async def _texts(keys: dict[type[SQLModel], str]) -> dict[type[SQLModel], Any]:
    async with get_async_session() as session:
        return {
            model: (
                await session.exec(
                    select(getattr(model, field)).where(model.key == keys[model])  # type: ignore[attr-defined]
                )
            ).one()
            for model, field in TEXTS
        }


async def _set_texts(
    keys: dict[type[SQLModel], str], texts: dict[type[SQLModel], Any]
) -> None:
    async with get_async_session() as session:
        for model, field in TEXTS:
            await session.exec(
                update(model)
                .where(model.key == keys[model])  # type: ignore[attr-defined]
                .values({field: texts[model]})
            )
        await session.commit()


@pytest.fixture
async def booted() -> AsyncIterator[None]:
    """The app booted once on its own database, with a catalog row for one
    live engine's model so that engine is seeded; that row and its engine
    are taken out again after."""
    async with get_async_session() as session:
        await listed(session, ENGINE["model"])
    await _boot()
    yield
    async with get_async_session() as session:
        await session.exec(delete(LiveEngine).where(LiveEngine.key == ENGINE["key"]))
        await session.exec(
            delete(LargeLanguageModel).where(
                col(LargeLanguageModel.model_id) == ENGINE["model"]
            )
        )
        await session.commit()


@pytest.mark.queryspy(allow_n_plus_one=True)  # a whole boot, twice
async def test_a_boot_never_puts_back_what_was_edited(booted: None) -> None:
    keys = await _first_keys()
    seeded = await _texts(keys)
    async with get_async_session() as session:
        agent = await queries.agent_by_slug(session, DEFAULT_AGENT_SLUG)
        assert agent is not None
        held = {
            "system_prompt": agent.system_prompt,
            "tools": [tool.name for tool in agent.tools],
            "context_modules": list(agent.context_modules),
        }
    assert held["tools"] and held["context_modules"]  # seeded with grants
    edited = {"system_prompt": MINE, "tools": [], "context_modules": []}
    try:
        await _set_texts(keys, dict.fromkeys(seeded, MINE))
        await update_agent(DEFAULT_AGENT_SLUG, edited, source="test")

        await _boot()

        assert await _texts(keys) == dict.fromkeys(seeded, MINE)
        async with get_async_session() as session:
            agent = await queries.agent_by_slug(session, DEFAULT_AGENT_SLUG)
            assert agent is not None
            assert (agent.system_prompt, agent.tools, agent.context_modules) == (
                MINE,
                [],
                [],
            )
    finally:
        await _set_texts(keys, seeded)
        await update_agent(DEFAULT_AGENT_SLUG, held, source="test")
