"""A card drawn earlier in the conversation (a call is one) goes back up as
it was saved (``redraw.drawn_cards``)."""

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.steps import drawing
from app.core.tools import result_data
from app.services.ai.domains.chat import redraw
from app.services.ai.domains.chat.cards import card_stage
from app.services.ai.domains.chat.user_memory import memory_user
from app.services.ai.models.chat_card import ChatCard
from tests._session import opens, rows_of

GROCERIES = {"title": "Groceries by month", "measure": "Spent", "rows": []}
BUGS = GROCERIES | {"title": "Bugs by week"}


@pytest.fixture(autouse=True)
async def groceries(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> ChatCard:
    """Two trends drawn in conv-1, the groceries first."""
    monkeypatch.setattr(redraw, "get_async_session", opens(async_db_session))
    first, second = (
        ChatCard(conversation_id="conv-1", kind="trend", payload=payload)
        for payload in (GROCERIES, BUGS)
    )
    async_db_session.add(first)
    await async_db_session.commit()
    async_db_session.add(second)
    await async_db_session.commit()
    return first


async def _asked(show: str = "", conversation: str = "conv-1") -> dict[str, Any]:
    with memory_user("0", conversation_id=conversation):
        return result_data(await redraw.drawn_cards(show))


@pytest.mark.queryspy(allow_n_plus_one=True)  # listed twice, by design
async def test_this_conversations_cards_are_listed_newest_first() -> None:
    listed = (await _asked())["cards"]

    assert [card["title"] for card in listed] == [BUGS["title"], GROCERIES["title"]]
    assert (await _asked(conversation="conv-2"))["cards"] == []


@pytest.mark.queryspy(allow_n_plus_one=True)  # listed again after, by design
async def test_one_is_put_back_up_as_a_copy_of_what_was_saved(
    async_db_session: AsyncSession, groceries: ChatCard
) -> None:
    told: list[str] = []

    with card_stage(heard=True) as staged, drawing(told.append):
        shown = await _asked("groceries trend")

    copy = await async_db_session.get(ChatCard, shown["id"])
    assert copy is not None and copy.id != groceries.id
    assert copy.payload == GROCERIES and shown["say"]
    assert staged == [{"kind": "chat_card", "id": copy.id}] and told == [copy.id]
    assert len((await _asked())["cards"]) == 2  # its copy is not another


async def test_nothing_is_shown_where_no_card_can_be_seen(
    async_db_session: AsyncSession,
) -> None:
    refused = await _asked("trend")

    assert "No one can see a card" in refused["error"]
    assert len(await rows_of(async_db_session, ChatCard)) == 2  # and no copy made


async def test_no_match_says_what_there_is() -> None:
    with card_stage() as staged:
        refused = await _asked("velocity")

    assert str(GROCERIES["title"]) in refused["error"] and staged == []
