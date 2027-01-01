"""Cards the assistant draws, in the thread (tested on the Overseer's mount).

A drawn card rides the trace as a marker; the settled message places a
loader for it, and the card route draws the kind's template from the
card's frozen payload. The trend is a line chart drawn by the app's own
chart code; a card that is gone says so quietly (200, never 404).
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
import pytest

from app.components.backend.api.ai.service import ai_service
from app.components.web_frontend.chat_surface import drawn_card_urls
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.services.ai.models import AIProvider, MessageRole
from tests.services.ai._cards import kept_card
from tests.web import cards
from tests.web.cards import CARDS, PAYLOADS, inline, stored
from tests.web.conftest import HX
from tests.web.dom import chart_data, none, one, select, text
from tests.web.overseer import VIEWER

client = cards.client


@pytest.fixture
def hx(client: TestClient) -> TestClient:
    client.headers.update(HX)
    return client


@pytest.fixture
async def drawn() -> dict[str, str]:
    """A conversation whose answer drew one card of each kind."""
    conversation = await ai_service.conversation_manager.create_conversation(
        provider=AIProvider.OLLAMA,
        model="gpt-5.6-luna",
        user_id=VIEWER,
        surface=OVERSEER.surface,
    )
    ids = {
        kind: await kept_card(conversation.id, kind, payload)
        for kind, payload in PAYLOADS.items()
    }
    conversation.add_message(MessageRole.USER, "Show me")
    reply = conversation.add_message(
        MessageRole.ASSISTANT,
        "Here it is.",
        metadata={
            "tool_trace": [
                {
                    "tool": "run_code",
                    "code": "await draw_card(...)",
                    "result": "ok",
                    "component": [{"kind": "chat_card", "id": ids["trend"]}],
                }
            ]
        },
    )
    await ai_service.conversation_manager.save_conversation(conversation)
    return {**ids, "conversation": conversation.id, "message": reply.id}


class TestInTheThread:
    def test_the_answer_places_a_loader_for_its_card(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        html = hx.get(
            f"{OVERSEER.path}/messages/{drawn['conversation']}/{drawn['message']}"
        ).text
        loader = one(html, "[data-card-load]")
        assert loader.get("hx-get") == f"{CARDS}/{drawn['trend']}"
        assert loader.get("hx-trigger") == "load"

    # Three requests (the answer, its card, the card larger), each reading
    # the conversation: three reads by construction, not a loop.
    @pytest.mark.queryspy(allow_n_plus_one=True)
    def test_a_reload_keeps_the_card_drawn_not_draws_it_again(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        """A call's thread reloads as each turn is saved, while she is
        still talking about its card: the card already up is moved into
        the reload (htmx keeps an ``hx-preserve`` element by its id), not
        drawn again mid-sentence (2026-10-24)."""
        html = hx.get(
            f"{OVERSEER.path}/messages/{drawn['conversation']}/{drawn['message']}"
        ).text
        loader = one(html, "[data-card-load]")
        card = one(hx.get(f"{CARDS}/{drawn['trend']}").text, "[data-card]")
        assert loader.get("id") and loader.get("id") == card.get("id")
        assert "hx-preserve" in loader.attrib
        # A card kept too would keep its own loader when it loads.
        assert "hx-preserve" not in card.attrib
        large = hx.get(f"{CARDS}/{drawn['trend']}?size=large").text
        assert not one(large, "[data-card]").get("id")  # the dialog's is a copy


def _card(client: TestClient, card_id: str, kind: str) -> Any:
    """The card ``kind`` drew, as the thread draws it."""
    return one(inline(client, card_id), f"[data-card={kind}]")


class TestTheCards:
    def test_a_trend_is_a_line_drawn_by_the_apps_chart_code(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        card = _card(hx, drawn["trend"], "trend")
        assert "Groceries by month" in text(card)
        data = chart_data(card, "line")
        # Cents in the payload, dollars on the chart - its axis is money.
        assert data["series"][0]["values"] == [612.5, 589.0]
        assert len(data["labels"]) == 2

    def test_a_bar_is_a_bar_chart(self, hx: TestClient, drawn: dict[str, str]) -> None:
        """Vertical bars in the order the assistant gave them, drawn by the app's
        chart code: the highest bright teal, the lowest violet, the rest a
        darker teal (Pulse's day-of-week chart)."""
        data = chart_data(_card(hx, drawn["bar"], "bar"), "bar")
        assert data["labels"] == ["ShopRite", "Amazon", "Starbucks"]
        (series,) = data["series"]
        assert series["values"] == [400.0, 250.0, 100.0]
        assert series["tones"] == ["high", "mid", "low"]

    async def test_a_bar_too_small_to_see_is_named_instead(
        self, hx: TestClient
    ) -> None:
        """Beside a house, a card and a checking account drew empty columns
        (2026-12-24): they are named under the title, never dropped in silence."""
        rows = [
            {"label": "House", "value": 53_347_000},
            {"label": "Mortgage", "value": -31_544_500},
            {"label": "Amex", "value": -678_286},
            {"label": "Checking", "value": 544_558},
        ]
        payload = {"title": "Where we stand", "measure": "Balance", "rows": rows}
        card = _card(hx, await stored("bar", payload), "bar")
        data = chart_data(card, "bar")

        assert data["labels"] == ["House", "Mortgage"]
        assert data["series"][0]["values"] == [533_470.0, -315_445.0]
        note = "Too small to draw: Amex (-$6,782.86), Checking ($5,445.58)"
        assert note in text(card)

    async def test_a_month_too_small_to_see_keeps_its_place(
        self, hx: TestClient
    ) -> None:
        """Taken out, the months either side of it would read as neighbours."""
        months = {"2026-09": 90_000, "2026-10": 100, "2026-11": 80_000}
        rows = [{"label": month, "value": value} for month, value in months.items()]
        payload = {"title": "Travel by month", "measure": "Spent", "rows": rows}
        card = _card(hx, await stored("bar", payload), "bar")

        assert chart_data(card, "bar")["series"][0]["values"] == [900.0, 1.0, 800.0]
        assert "Too small to draw" not in text(card)

    def test_a_pie_is_a_doughnut(self, hx: TestClient, drawn: dict[str, str]) -> None:
        """Parts of a whole, drawn like the Overview's spending chart."""
        data = chart_data(_card(hx, drawn["pie"], "pie"), "doughnut")
        assert data["labels"] == ["Long Term Care", "Groceries"]
        assert data["series"][0]["values"] == [6100.0, 3693.54]

    def test_a_comparison_works_out_the_change_itself(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        card = _card(hx, drawn["compare"], "compare")
        assert text(one(card, "[data-change]")) == "-25.0%"

    async def test_a_share_charts_as_a_percent(self, hx: TestClient) -> None:
        """A share is a percent to one decimal (the app's own ``percent``
        format), never a count or dollars."""
        rows = [
            {"date": "2026-08-01", "value": 86.1},
            {"date": "2026-10-01", "value": 39.4},
        ]
        trend = {
            "title": "Bot share",
            "measure": "Bot share",
            "unit": "percent",
            "rows": rows,
        }
        data = chart_data(_card(hx, await stored("trend", trend), "trend"), "line")
        assert data["format"] == "percent"
        assert data["series"][0]["values"] == [86.1, 39.4]

    async def test_a_share_compares_as_a_percent(self, hx: TestClient) -> None:
        shares = {"unit": "percent", "before": 55.1, "after": 29.3}
        kept = await stored("compare", PAYLOADS["compare"] | shares)
        card = _card(hx, kept, "compare")
        figures = [text(n) for n in select(card, ".tabular-nums")]
        assert figures[:2] == ["55.1%", "29.3%"]
        # Two percents differ by points, not by a percent of a percent.
        assert text(one(card, "[data-change]")) == "-25.8 pts"

    def test_a_table_heads_every_column(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        heads = select(_card(hx, drawn["table"], "table"), "th")
        assert [text(h) for h in heads] == ["Month", "Charged", "Note"]

    def test_figures_line_up_and_words_wrap(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        """A column of figures sits right, for comparing; a column of words
        reads left and wraps, so the card widens with what it holds."""
        html = inline(hx, drawn["table"])
        assert [text(h) for h in select(html, "th.text-right")] == ["Charged"]
        assert [text(c) for c in select(html, "td.text-right")] == ["$18.00"]
        assert [text(c) for c in select(html, "td.whitespace-normal")] == [
            "Paid late; letter sent"
        ]
        one(html, "[data-card=table][data-snug]")

    @pytest.mark.queryspy(allow_n_plus_one=True)  # the card, then larger
    def test_a_card_opens_larger_in_the_dialog(
        self, hx: TestClient, drawn: dict[str, str]
    ) -> None:
        larger = _card(hx, drawn["bar"], "bar").get("hx-get")
        assert larger == f"{CARDS}/{drawn['bar']}?size=large"

        large = hx.get(larger).text

        none(large, "html")
        assert one(large, "[data-card=bar]").get("hx-get") is None

    @pytest.mark.parametrize("path_client", ["client", "hx"])
    def test_a_card_that_is_gone_says_so_quietly(
        self, request: pytest.FixtureRequest, path_client: str
    ) -> None:
        response = request.getfixturevalue(path_client).get(f"{CARDS}/nope")
        assert response.status_code == 200
        one(response.text, "[data-card-missing]")

    @pytest.mark.queryspy(allow_n_plus_one=True)  # two asks in turn
    async def test_a_card_in_someone_elses_conversation_is_as_good_as_gone(
        self, hx: TestClient
    ) -> None:
        """Read or drawn again: its figures are theirs."""
        theirs = await stored("bar", PAYLOADS["bar"], user_id="someone-else")

        for answer in (
            hx.get(f"{CARDS}/{theirs}"),
            hx.post(f"{CARDS}/{theirs}/again"),
        ):
            assert answer.status_code == 200
            one(answer.text, "[data-card-missing]")
            assert "ShopRite" not in answer.text


@pytest.mark.parametrize(
    ("trace", "shown"),
    [
        (
            [
                {"tool": "run_code", "component": [{"kind": "chat_card", "id": "abc"}]},
                {
                    "tool": "propose",
                    "component": {"kind": "pending_change", "pending_change_id": "7"},
                },
            ],
            "abc",
        ),
        # Drawn, then fixed and drawn again: one card per answer, the last.
        (
            [
                {
                    "tool": "run_code",
                    "component": [{"kind": "chat_card", "id": "first"}],
                },
                {
                    "tool": "run_code",
                    "component": [{"kind": "chat_card", "id": "fixed"}],
                },
            ],
            "fixed",
        ),
    ],
)
def test_the_card_is_the_last_one_the_reply_drew(
    trace: list[dict[str, Any]], shown: str
) -> None:
    assert drawn_card_urls(OVERSEER, trace) == [f"{CARDS}/{shown}"]
