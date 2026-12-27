"""ConversationStore — durable single-thread-per-(surface, subject, user)."""

from __future__ import annotations

from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.conversation import Conversation, ConversationMessage
from app.services.ai.domains.chat.chat_kit import ChatMessage, ConversationStore


async def _said(
    db: AsyncSession,
    user_text: str,
    assistant_text: str,
    user_id: str = "7",
    subject_id: int = 3,
    surface: str = "metrics",
) -> None:
    await ConversationStore(surface).append_turn(
        db,
        user_id=user_id,
        subject_id=subject_id,
        user_text=user_text,
        assistant_text=assistant_text,
    )


async def _tail(db: AsyncSession, limit: int = 40) -> list[ChatMessage]:
    """User 7's thread about subject 3 on the metrics page."""
    return await ConversationStore("metrics").load_tail(
        db, user_id="7", subject_id=3, limit=limit
    )


async def test_append_then_load_round_trips_in_order(
    async_db_session: AsyncSession,
) -> None:
    await _said(async_db_session, "how are downloads?", "Up 8% this week.")
    tail = await _tail(async_db_session)
    assert [(m.role, m.content) for m in tail] == [
        ("user", "how are downloads?"),
        ("assistant", "Up 8% this week."),
    ]
    # Restored turns carry a UTC timestamp (Z-marked) for the UI; the user's
    # is at or before the assistant's (strictly-increasing per-turn stamps).
    assert all(m.timestamp and m.timestamp.endswith("Z") for m in tail)
    assert tail[0].timestamp <= tail[1].timestamp


async def test_second_turn_reuses_the_same_conversation(
    async_db_session: AsyncSession,
) -> None:
    for i in range(3):
        await _said(async_db_session, f"q{i}", f"a{i}")
    convs = (
        await async_db_session.exec(
            select(Conversation).where(Conversation.user_id == "7")
        )
    ).all()
    assert len(convs) == 1  # one rolling thread, not one per turn
    assert convs[0].id == "metrics:3:7"
    msgs = (await async_db_session.exec(select(ConversationMessage))).all()
    assert len(msgs) == 6  # 3 turns x (user + assistant)


async def test_load_tail_limits_and_keeps_newest(
    async_db_session: AsyncSession,
) -> None:
    for i in range(5):
        await _said(async_db_session, f"q{i}", f"a{i}")
    # 10 messages total; ask for the last 4 -> the two newest turns, in order.
    tail = await _tail(async_db_session, limit=4)
    assert [m.content for m in tail] == ["q3", "a3", "q4", "a4"]


async def test_threads_are_isolated_by_subject_user_and_surface(
    async_db_session: AsyncSession,
) -> None:
    await _said(async_db_session, "p3", "a")
    await _said(async_db_session, "p9", "a", subject_id=9)
    await _said(async_db_session, "u8", "a", user_id="8")
    await _said(async_db_session, "s", "a", surface="support")
    only_p3 = await _tail(async_db_session)
    assert [m.content for m in only_p3] == ["p3", "a"]


async def test_empty_thread_loads_nothing(async_db_session: AsyncSession) -> None:
    tail = await _tail(async_db_session)
    assert tail == []
