"""Reads for the chat domain: conversations and their messages, agent
rows, context modules, per-user memory, and sentiment verdicts.

Everything runs on an ``AsyncSession``: the conversation store is
async like every other store, so nothing here waits on the event loop.
Statement builders only - no business logic, no writes.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_
from sqlalchemy.orm import selectinload
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.conversation import Conversation, ConversationMessage
from app.services.ai.models.agents import (
    Agent,
    AgentPromptChange,
    AgentUserMemory,
    ContextModule,
    ContextModuleEntry,
    Tool,
)
from app.services.ai.models.answer_length import RULE, AnswerLength
from app.services.ai.models.conversation import ConversationStats
from app.services.ai.models.llm import LargeLanguageModel
from app.services.ai.models.sentiment import SentimentAnalysis
from app.services.shared.queries import within

# --- Conversations (ConversationManager) --------------------------------


async def messages_for_conversation(
    session: AsyncSession, conversation_id: str
) -> Sequence[ConversationMessage]:
    return (
        await session.exec(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.timestamp)
        )
    ).all()


async def conversations_with_messages(
    session: AsyncSession, **said: str | None
) -> Sequence[Conversation]:
    """Conversations, newest activity first, messages loaded in two queries
    instead of one per row; only those whose ``meta_data`` says what
    ``said`` does (``user_id``, ``surface``, ``subject``), where given."""
    return (
        await session.exec(
            select(Conversation)
            .where(
                *(
                    Conversation.meta_data[key].as_string() == value  # type: ignore[index]
                    for key, value in said.items()
                    if value
                )
            )
            .options(selectinload(Conversation.messages))  # type: ignore[arg-type]
            .order_by(Conversation.updated_at.desc())
        )
    ).all()


async def conversation_count(session: AsyncSession) -> int:
    return (await session.exec(select(func.count()).select_from(Conversation))).one()


async def message_count(session: AsyncSession) -> int:
    return (
        await session.exec(select(func.count()).select_from(ConversationMessage))
    ).one()


async def conversation_stats(session: AsyncSession) -> ConversationStats:
    """How much has been said, across every user."""
    conversations = await conversation_count(session)
    messages = await message_count(session)
    return ConversationStats(
        total_conversations=conversations,
        total_messages=messages,
        unique_users=await distinct_user_count(session),
        average_messages_per_conversation=(
            messages / conversations if conversations else 0
        ),
    )


async def distinct_user_count(session: AsyncSession) -> int:
    """Distinct ``meta_data.user_id`` values, extracted in SQL on either
    engine (``->>`` on Postgres, ``json_extract`` on SQLite)."""
    user_id = Conversation.meta_data["user_id"].as_string()  # type: ignore[index]
    return (
        await session.exec(
            select(func.count(func.distinct(user_id))).where(user_id.is_not(None))
        )
    ).one()


async def conversation_ids_before(
    session: AsyncSession, cutoff: datetime
) -> Sequence[str]:
    return (
        await session.exec(
            select(Conversation.id).where(Conversation.updated_at < cutoff)
        )
    ).all()


async def existing_message_ids(session: AsyncSession, ids: Iterable[str]) -> set[str]:
    """Which of ``ids`` are already stored, in one statement."""
    ids = list(ids)
    if not ids:
        return set()
    return set(
        (
            await session.exec(
                select(ConversationMessage.id).where(
                    col(ConversationMessage.id).in_(ids)
                )
            )
        ).all()
    )


# --- Conversations (async) ---------------------------------------------


async def recent_conversations_for(
    session: AsyncSession,
    *,
    user_id: str,
    limit: int,
    since: datetime | None = None,
) -> Sequence[Conversation]:
    stmt = (
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(col(Conversation.updated_at).desc())
        .limit(limit)
    )
    stmt = stmt.where(*within(col(Conversation.updated_at), since, None))
    return (await session.exec(stmt)).all()


async def recent_messages(
    session: AsyncSession, conversation_id: str, limit: int
) -> Sequence[ConversationMessage]:
    """The newest ``limit`` messages, newest first."""
    return (
        await session.exec(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(col(ConversationMessage.timestamp).desc())
            .limit(limit)
        )
    ).all()


async def latest_message_timestamp(
    session: AsyncSession, conversation_id: str
) -> datetime | None:
    return (
        await session.exec(
            select(func.max(ConversationMessage.timestamp)).where(
                ConversationMessage.conversation_id == conversation_id
            )
        )
    ).one()


def _unscored() -> tuple[Any, ...]:
    """Where a conversation still wants a verdict: none yet, and something
    said in it. One with no messages never gets a verdict, so picked it
    would be picked again on every run."""
    # ponytail: empty conversations exist only because a row is made before
    # its first message (a chat turn that failed, a meeting's live call no one
    # spoke to). A conversation should not exist without a message; once
    # meetings' conversations are joined with the others and none is left
    # orphaned, the messages test can go.
    scored = select(SentimentAnalysis.id).where(
        SentimentAnalysis.conversation_id == Conversation.id
    )
    said = Conversation.messages.any(ConversationMessage.content != "")  # type: ignore[attr-defined]
    return (~scored.exists(), said)


async def unscored_conversations(session: AsyncSession) -> Sequence[Conversation]:
    """Oldest-first conversations with no sentiment verdict, messages
    loaded."""
    return (
        await session.exec(
            select(Conversation)
            .where(*_unscored())
            .options(selectinload(Conversation.messages))  # type: ignore[arg-type]
            .order_by(Conversation.updated_at)  # type: ignore[arg-type]
        )
    ).all()


async def unscored_conversation_ids(session: AsyncSession) -> Sequence[str]:
    """The ids of ``unscored_conversations``, oldest first."""
    return (
        await session.exec(
            select(Conversation.id)
            .where(*_unscored())
            .order_by(Conversation.updated_at)  # type: ignore[arg-type]
        )
    ).all()


async def unscored_conversation(
    session: AsyncSession, conversation_id: str
) -> Conversation | None:
    """``conversation_id``, messages loaded, while it still wants a verdict;
    None once it has one (or is gone, or empty)."""
    return (
        await session.exec(
            select(Conversation)
            .where(Conversation.id == conversation_id, *_unscored())
            .options(selectinload(Conversation.messages))  # type: ignore[arg-type]
        )
    ).first()


async def sentiment_counts(
    session: AsyncSession, since: datetime | None = None
) -> Sequence[tuple[str, int]]:
    return (
        await session.exec(
            select(
                SentimentAnalysis.overall_sentiment,
                func.count(),  # type: ignore[arg-type]
            )
            .where(*within(SentimentAnalysis.created_at, since, None))
            .group_by(SentimentAnalysis.overall_sentiment)  # type: ignore[arg-type]
        )
    ).all()


async def performance_counts(
    session: AsyncSession, since: datetime | None = None
) -> Sequence[tuple[str, int]]:
    return (
        await session.exec(
            select(
                SentimentAnalysis.assistant_performance,
                func.count(),  # type: ignore[arg-type]
            )
            .where(*within(SentimentAnalysis.created_at, since, None))
            .group_by(SentimentAnalysis.assistant_performance)  # type: ignore[arg-type]
        )
    ).all()


async def average_sentiment_score(
    session: AsyncSession, since: datetime | None = None
) -> float | None:
    return (
        await session.exec(
            select(func.avg(SentimentAnalysis.overall_score)).where(  # type: ignore[arg-type]
                *within(SentimentAnalysis.created_at, since, None)
            )
        )
    ).one_or_none()


async def recent_negative_sentiments(
    session: AsyncSession, limit: int
) -> Sequence[SentimentAnalysis]:
    return (
        await session.exec(
            select(SentimentAnalysis)
            .where(
                col(SentimentAnalysis.overall_sentiment).in_(["negative", "frustrated"])
            )
            .order_by(col(SentimentAnalysis.created_at).desc())
            .limit(limit)
        )
    ).all()


# --- Agents, context modules, user memory (async) -----------------------


async def agent_by_slug(session: AsyncSession, slug: str) -> Agent | None:
    """The agent row with its tools loaded."""
    return (
        await session.exec(
            select(Agent).where(Agent.slug == slug).options(selectinload(Agent.tools))  # type: ignore[arg-type]
        )
    ).first()


async def answer_lengths(session: AsyncSession) -> dict[str, str]:
    """Every length's text by key, in order, the closing rule (``RULE``)
    among them."""
    # ponytail: resolved configs cache this text until an agent's prompt or
    # row changes (``agents_version``); an editor for these rows must move
    # that version too (stamp the agents' ``updated_at``).
    rows = await session.exec(
        select(AnswerLength).order_by(col(AnswerLength.sort_order))
    )
    return {row.key: row.text for row in rows.all()}


async def answer_levels(session: AsyncSession) -> list[str]:
    """The lengths an agent can take, in order: every one but the rule."""
    return [key for key in await answer_lengths(session) if key != RULE]


# Who serves an agent's model: the provider it runs on.
_SERVED = selectinload(Agent.llm).selectinload(LargeLanguageModel.served_by)  # type: ignore[arg-type]


async def agent_and_parent(
    session: AsyncSession, slug: str
) -> tuple[Agent | None, Agent | None]:
    """The agent row and the row it extends, tools loaded, in one query."""
    parent_slug = select(Agent.extends).where(Agent.slug == slug).scalar_subquery()
    rows = (
        await session.exec(
            select(Agent)
            .where(or_(Agent.slug == slug, Agent.slug == parent_slug))
            .options(
                selectinload(Agent.tools),  # type: ignore[arg-type]
                _SERVED,
            )
        )
    ).all()
    by_slug = {row.slug: row for row in rows}
    row = by_slug.get(slug)
    parent = by_slug.get(row.extends) if row is not None and row.extends else None
    return row, parent


async def prompt_changes(
    session: AsyncSession, agent_id: int
) -> Sequence[AgentPromptChange]:
    """One agent's prompt history, newest first."""
    return (
        await session.exec(
            select(AgentPromptChange)
            .where(AgentPromptChange.agent_id == agent_id)
            .order_by(col(AgentPromptChange.id).desc())
        )
    ).all()


async def agents_version(
    session: AsyncSession,
) -> tuple[int | None, datetime | None]:
    """The loader cache's version: the newest recorded prompt change and
    the newest agent edit (``updated_at``), in one read."""
    edited = select(func.max(Agent.updated_at)).scalar_subquery()
    newest = await session.exec(select(func.max(AgentPromptChange.id), edited))
    return tuple(newest.one())  # type: ignore[return-value]


async def active_agents(session: AsyncSession) -> Sequence[Agent]:
    """The active agents, ordered by slug, without their tools; who
    serves each one's model loaded (the engine it runs on)."""
    return (
        await session.exec(
            select(Agent)
            .where(col(Agent.is_active))
            .order_by(Agent.slug)  # type: ignore[arg-type]
            .options(_SERVED)
        )
    ).all()


async def all_agents(session: AsyncSession) -> Sequence[Agent]:
    """Every agent, tools loaded, ordered by slug."""
    return (
        await session.exec(
            select(Agent)
            .options(selectinload(Agent.tools))  # type: ignore[arg-type]
            .order_by(Agent.slug)  # type: ignore[arg-type]
        )
    ).all()


async def agent_rows(session: AsyncSession) -> Sequence[Agent]:
    """Every agent row, nothing related loaded."""
    return (await session.exec(select(Agent))).all()


async def tools_by_name(session: AsyncSession) -> dict[str, Tool]:
    """Every tool row, by name: what an agent can be granted."""
    return {tool.name: tool for tool in (await session.exec(select(Tool))).all()}


async def module_choices(session: AsyncSession) -> list[tuple[str, str]]:
    """Every context module as (slug, name), lowest priority number first:
    the modules an agent can be granted."""
    rows = await session.exec(
        select(ContextModule.slug, ContextModule.name).order_by(
            col(ContextModule.priority)
        )
    )
    return [(slug, name) for slug, name in rows.all()]


async def context_module_by_slug(
    session: AsyncSession, slug: str
) -> ContextModule | None:
    return (
        await session.exec(select(ContextModule).where(ContextModule.slug == slug))
    ).first()


async def context_modules_by_priority(
    session: AsyncSession, *, active_only: bool = True
) -> Sequence[ContextModule]:
    """Lowest priority number first - the order they render in."""
    stmt = select(ContextModule).order_by(ContextModule.priority)  # type: ignore[arg-type]
    if active_only:
        stmt = stmt.where(ContextModule.is_active)
    return (await session.exec(stmt)).all()


async def context_modules_by_slugs(
    session: AsyncSession, slugs: Iterable[str]
) -> dict[str, ContextModule]:
    rows = (
        await session.exec(
            select(ContextModule).where(ContextModule.slug.in_(list(slugs)))  # type: ignore[attr-defined]
        )
    ).all()
    return {module.slug: module for module in rows}


async def context_entry(
    session: AsyncSession, module_id: int, subject: str
) -> ContextModuleEntry | None:
    return (
        await session.exec(
            select(ContextModuleEntry).where(
                ContextModuleEntry.module_id == module_id,
                ContextModuleEntry.subject == subject,
            )
        )
    ).first()


async def context_entries_of(
    session: AsyncSession, module_id: int
) -> Sequence[ContextModuleEntry]:
    """Every subject's entry in one module."""
    return (
        await session.exec(
            select(ContextModuleEntry).where(ContextModuleEntry.module_id == module_id)
        )
    ).all()


async def context_entries_for(
    session: AsyncSession, module_ids: Iterable[int], subject: str
) -> dict[int, str]:
    """Each module's text for ``subject``, in one query: ``{module_id: text}``."""
    rows = (
        await session.exec(
            select(ContextModuleEntry.module_id, ContextModuleEntry.content).where(
                col(ContextModuleEntry.module_id).in_(list(module_ids)),
                ContextModuleEntry.subject == subject,
            )
        )
    ).all()
    return dict(rows)


async def user_memory_for(
    session: AsyncSession, user_id: str
) -> AgentUserMemory | None:
    return (
        await session.exec(
            select(AgentUserMemory).where(AgentUserMemory.user_id == user_id)
        )
    ).first()


async def user_memories_for(
    session: AsyncSession, user_ids: Iterable[str]
) -> Sequence[AgentUserMemory]:
    """Each of ``user_ids``' memory rows that exists, in one query."""
    return (
        await session.exec(
            select(AgentUserMemory).where(
                col(AgentUserMemory.user_id).in_(list(user_ids))
            )
        )
    ).all()
