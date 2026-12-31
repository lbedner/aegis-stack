"""What a stack card is made of (``stack_card``): the parts a selection
builds, its command, or the rule it breaks and what would satisfy it. How
it is drawn is ``tests/web/test_stack_card.py``'s."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.ownership import HOST, by_cli
from app.core.tools import result_data
from app.services.ai.domains.chat import cards, stack_card
from app.services.ai.domains.chat.cards import card_stage, draw_card
from app.services.ai.domains.chat.stack_card import StackAsk
from app.services.ai.domains.chat.user_memory import memory_user
from tests._session import opens
from tests.services.ai._cards import ASK, REFUSED


async def test_a_selection_is_staged_as_the_parts_it_builds() -> None:
    card = await stack_card.prepare(ASK)
    parts = {part.key: part for part in card.parts}
    assert parts["auth"].options == ["org"] and not parts["auth"].brought
    assert parts["ai"].options == ["anthropic", "rag"]
    assert parts["database"].brought
    assert parts["inference"].brought
    assert parts["inference"].options == ["no_chat", "embeddings"]
    assert card.command.startswith("uvx aegis-stack init ")


async def test_a_refused_selection_says_its_rule_and_its_fix() -> None:
    """What she asked for, the rule it breaks in its own sentence, and what
    would satisfy it: no command, as ``init`` would build nothing."""
    card = await stack_card.prepare(REFUSED)
    assert not card.command
    assert any("database" in rule for rule in card.rules)
    assert card.missing == ["database"]
    assert {by_cli("redis"), "auth"} <= {part.key for part in card.parts}


async def test_a_refused_blueprint_is_the_parts_it_stands_for() -> None:
    card = await stack_card.prepare(
        StackAsk(title="Old", blueprint="finance", python_version="2.7")
    )
    assert card.rules and not card.command
    assert "finance" in {part.key for part in card.parts}
    # One the menu does not list stands for nothing but its rule.
    unknown = await stack_card.prepare(StackAsk(title="?", blueprint="nope"))
    assert unknown.rules and {p.key for p in unknown.parts} == {HOST, "frontend"}


async def test_drawn_it_answers_what_the_check_found(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One call, not a ``stack_check`` and then the draw: the draw
    hands back the card it kept, its command or the rules it breaks."""
    monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
    with memory_user("0", conversation_id="conv-1"), card_stage():
        built = result_data(await draw_card("stack", ASK.model_dump()))
        refused = result_data(await draw_card("stack", REFUSED.model_dump()))
    assert built["card"]["command"].startswith("uvx aegis-stack init ")
    assert refused["card"]["missing"] == ["database"]
    assert not refused["card"]["command"]


@pytest.mark.parametrize("ask", [{}, {"components": ""}])
async def test_no_selection_is_nothing_to_draw(ask: dict[str, str]) -> None:
    with pytest.raises(ValueError, match="selection"):
        await stack_card.prepare(StackAsk(title="Empty", **ask))


async def test_a_stray_comma_is_not_a_part() -> None:
    card = await stack_card.prepare(StackAsk(title="Comma", services="auth,"))
    assert "auth" in {part.key for part in card.parts}
