"""In-conversation components: typed data in, system-rendered control out.

The generative-UI foundation (FW-05): the model contributes DATA (via
tool results); presentation is system code keyed by ``kind``. The
pending-change card is the first kind - it renders the stored queue
row, which is exactly what approval executes, so what the user sees and
what runs cannot diverge.
"""

import json
from types import SimpleNamespace
from typing import Any

import flet as ft
import pytest

from app.components.frontend.controls.buttons import IconCopyButton
from app.components.frontend.controls.chat.attachments_ui import ReplayRetention
from app.components.frontend.controls.chat.components import (
    CARD_WIDTH,
    PendingChangeBatchCard,
    components_from_trace,
    render_component,
)
from app.components.frontend.controls.chat.drawn_card import DrawnCard
from app.components.frontend.controls.chat.message import ChatMessageBubble
from app.components.frontend.controls.chat.model_picker import ModelPickerDialog
from app.components.frontend.controls.chat.panel import ChatPanel
from app.components.frontend.dashboard.modals.modal_sections.chart_line import (
    LineChartCard,
)
from app.components.frontend.theme import AegisTheme as Theme
from tests.components.frontend._tree import accent_texts, found, rendered, texts, walk

pytestmark = pytest.mark.usefixtures("card_tools")

_CHANGE = {
    "id": 7,
    "change_type": "transaction.categorize",
    "title": "Categorize a transaction",
    "status": "pending",
    "display": [
        {"label": "Transaction", "value": "Shelly's Deli ($8.97 on 2026-06-10)"},
        {"label": "Category", "value": "Food & Dining:Eating Out"},
    ],
}


async def _noop_action(*_: Any) -> None:
    return None


def _card(change: dict[str, Any]) -> Any:
    """The card for a stored change, or for a batch of them."""
    kind = "pending_change_batch" if "batch_id" in change else "pending_change"
    return render_component(
        kind, change, on_action=_noop_action, on_batch_action=_noop_action
    )


def _from_trace(*trace: dict[str, Any]) -> list[Any]:
    return components_from_trace(
        list(trace), on_action=_noop_action, on_batch_action=_noop_action
    )


def _teal(card: Any) -> list[str]:
    return accent_texts(card, Theme.Colors.PRIMARY)


def test_an_unknown_kind_renders_nothing() -> None:
    """A payload the frontend does not understand degrades to absence,
    never to a crash or a raw dict on screen."""
    assert render_component("hologram", {"x": 1}, on_action=_noop_action) is None


class TestPendingChangeCard:
    def test_a_pending_card_shows_the_stored_row_and_both_actions(self) -> None:
        """Unfolded, and narrow: a confirmation is a focused decision, not
        a banner stretched across the transcript."""
        card = _card(
            {
                **_CHANGE,
                "proposed_by_agent": "mcp:claude-code",
                "error": "Transaction 999 not found.",
            }
        )
        text = rendered(card)
        for shown in (
            "Categorize a transaction",
            "Shelly's Deli ($8.97 on 2026-06-10)",
            "Food & Dining:Eating Out",
            "Approve",
            "Reject",
            "mcp:claude-code",
            "Transaction 999 not found.",
        ):
            assert shown in text
        assert card.width == CARD_WIDTH <= 440

    def test_a_resolved_card_folds_to_its_title_and_outcome(self) -> None:
        """A decided card is history, not homework: its actions are gone,
        and its detail opens on demand."""
        card = _card({**_CHANGE, "status": "approved"})
        shown = texts(card)
        assert "Categorize a transaction" in shown
        assert "Approved" in shown  # the status chip
        assert "Approve" not in shown  # the button label, gone
        assert "Reject" not in shown
        opened = []
        for _ in range(3):
            opened.append("Shelly's Deli" in rendered(card))
            card.toggle_expanded()
        assert opened == [False, True, False]

    def test_a_withdrawn_card_says_so_and_why(self) -> None:
        """A withdrawal is stored as a rejection with a note, but it is not
        the user's "no" - it is the assistant taking its own card back.
        The card says Withdrawn, and shows the reason, even folded."""
        withdrawn = {
            **_CHANGE,
            "status": "rejected",
            "note": "Withdrawn by finance-assistant. Superseded by the five-row card.",
        }
        shown = texts(_card(withdrawn))
        assert "Withdrawn" in shown
        assert "Rejected" not in shown
        assert any("Superseded by the five-row card" in t for t in shown)

    @pytest.mark.parametrize("answer", ["approved", None])
    async def test_a_history_card_refreshes_to_the_queues_truth(
        self, answer: str | None
    ) -> None:
        """A card rendered from a history snapshot says whatever was true at
        propose time; acting on another surface must reach it. A fetch that
        failed leaves it alone."""
        card = _card(_CHANGE)
        asked: list[int] = []

        async def fetch(change_id: int) -> dict[str, Any] | None:
            asked.append(change_id)
            return {**_CHANGE, "status": answer} if answer else None

        await card.refresh_from(fetch)

        assert asked == [7]
        shown = texts(card)
        assert ("Approved" in shown) is bool(answer)
        assert ("Approve" in shown, "Reject" in shown) == (not answer, not answer)


_BATCH = {
    "batch_id": "b-1",
    "change_type": "transaction.categorize",
    "title": "Categorize a transaction",
    "items": [
        {
            "id": 11,
            "status": "pending",
            "display": [
                {"label": "Transaction", "value": "Store 0 ($10.00 on 2026-08-01)"},
                {"label": "Category", "value": "Uncategorized \u2192 Groceries"},
            ],
        },
        {
            "id": 12,
            "status": "pending",
            "display": [
                {"label": "Transaction", "value": "Store 1 ($11.00 on 2026-08-02)"},
                {"label": "Category", "value": "Uncategorized \u2192 Groceries"},
            ],
        },
    ],
}


class TestBatchCard:
    def test_a_veto_shrinks_the_approve_count(self) -> None:
        """Vetoing a row is a per-row decision inside the one bulk
        decision: the approve button says exactly how many will land."""
        card = _card(_BATCH)
        text = rendered(card)
        assert "Store 0" in text and "Store 1" in text
        assert "Reject all" in text
        for left in (2, 1, 2):
            assert f"Approve all ({left})" in rendered(card)
            card.toggle_veto(11)

    def test_a_resolved_batch_folds_to_its_outcome(self) -> None:
        first, second = _BATCH["items"]
        card = _card(
            {
                **_BATCH,
                "items": [
                    {**first, "status": "approved"},
                    {**second, "status": "rejected"},
                ],
            }
        )
        text = rendered(card)
        assert "1 approved" in text
        assert "1 rejected" in text
        assert "Approve all" not in text
        assert "Store 0" not in text  # rows folded away
        card.toggle_expanded()
        assert "Store 0" in rendered(card)

    def test_a_withdrawn_batch_says_withdrawn_not_rejected(self) -> None:
        """The assistant retracting its own card is not the user saying
        no; the folded summary keeps that distinction."""
        items = [
            {"id": 1, "status": "rejected", "note": "Withdrawn by x."},
            {"id": 2, "status": "rejected", "note": "Withdrawn by x."},
            {"id": 3, "status": "rejected"},
        ]
        summary = PendingChangeBatchCard._outcome_summary(items)
        assert summary == "1 rejected, 2 withdrawn"


class TestTargetCategoryHighlight:
    """A "before → after" value renders its target in accent teal: the
    eye lands on what will change, not on the prose around it."""

    def test_only_the_target_is_teal(self) -> None:
        arrow = {
            "label": "Category",
            "value": "Uncategorized \u2192 Food & Dining:Eating Out",
        }
        card = _card({**_CHANGE, "display": [_CHANGE["display"][0], arrow]})
        assert _teal(card) == ["Food & Dining:Eating Out"]
        assert "Uncategorized \u2192 " in rendered(card)

        assert any("Groceries" in t for t in _teal(_card(_BATCH)))

    @pytest.mark.parametrize("batch", ["_BATCH", "_SPLIT_BATCH"])
    def test_a_rejected_row_stays_dim(self, batch: str) -> None:
        """Teal marks what WILL happen; a rejected row won't."""
        rows = globals()[batch]
        rejected = [{**item, "status": "rejected"} for item in rows["items"]]
        card = _card({**rows, "items": rejected})
        card.toggle_expanded()
        assert _teal(card) == []


_SPLIT_CHANGE = {
    "id": 9,
    "pending_change_id": 9,
    "change_type": "transaction.split",
    "title": "Split a transaction",
    "status": "pending",
    "display": [
        {"label": "Transaction", "value": "Target ($20.47 on Aug 27, 2026)"},
        {"label": "School supplies", "value": "$3.99"},
        {"label": "Groceries", "value": "$16.48"},
    ],
}

_SPLIT_BATCH = {
    "batch_id": "b-split",
    "change_type": "transaction.split",
    "title": "Split a transaction",
    "items": [
        {
            "id": 21,
            "status": "pending",
            "display": _SPLIT_CHANGE["display"],
        },
    ],
}


class TestReadableDetailRows:
    """A card's detail rows read as a person's line items, not a
    dot-joined log line: each row keeps its own label and lands on its
    own line. A plain (non-arrow) value is new information being
    proposed, so it pops in accent teal the same way an arrow's target
    does; the subject line (payee/amount/date) is context, never teal."""

    @pytest.mark.parametrize("change", [_SPLIT_CHANGE, _SPLIT_BATCH])
    def test_each_split_line_is_its_own_with_its_amount_teal(
        self, change: dict[str, Any]
    ) -> None:
        card = _card(change)
        shown = texts(card)
        assert "School supplies" in shown
        assert "Groceries" in shown
        teal = _teal(card)
        assert "$3.99" in teal
        assert "$16.48" in teal
        assert "Target ($20.47 on Aug 27, 2026)" not in teal
        # OUTLINE is a border token, near-invisible as body text on a dark
        # card: a live label needs SecondaryText's own legible default.
        (label,) = [
            n for n in walk(card) if getattr(n, "value", None) == "School supplies"
        ]
        assert label.color != ft.Colors.OUTLINE

    def test_a_memo_carrying_value_teals_only_the_price(self) -> None:
        """ "$3.99 · groceries" highlights the money, not the prose - a
        wall of teal marks nothing."""
        memo = {"label": "Groceries", "value": "$3.99 · root beer and candy"}
        display = [_SPLIT_CHANGE["display"][0], memo]
        card = _card({**_SPLIT_CHANGE, "display": display})

        teal = _teal(card)
        assert "$3.99" in teal
        assert not any("root beer" in t for t in teal)
        assert "root beer and candy" in rendered(card)


_SINGLE_MARKER = {
    "kind": "pending_change",
    "pending_change_id": 7,
    "change_type": "transaction.categorize",
    "title": "Categorize a transaction",
    "status": "pending",
}
_BATCH_MARKER = {
    "kind": "pending_change_batch",
    "batch_id": "b-9",
    "change_type": "transaction.tag",
    "title": "Tag a transaction",
    "count": 9,
}


class TestTraceExtraction:
    """The trail is the transport. A card builds from the trace's compact
    marker when present - the clipped result blob is display-only and may be
    truncated JSON."""

    @pytest.mark.parametrize(
        ("entry", "drawn"),
        [
            pytest.param(
                {
                    "tool": "propose_many",
                    "result": '{"batch_id": "b-9", "items": [{"trunca',
                    "component": _BATCH_MARKER,
                },
                ["b-9"],
                id="a_batch_marker_despite_a_mangled_result",
            ),
            pytest.param(
                {
                    "tool": "propose",
                    "result": "not json at all",
                    "component": _SINGLE_MARKER,
                },
                [7],
                id="a_single_marker",
            ),
            # "Show the card again": one entry per card still open.
            pytest.param(
                {
                    "tool": "pending",
                    "result": '{"pending": [...]}',
                    "component": [_BATCH_MARKER, _SINGLE_MARKER],
                },
                ["b-9", 7],
                id="a_pending_listing_redraws_every_card",
            ),
            # Recorded before markers: the result itself is the change.
            pytest.param(
                {
                    "tool": "propose",
                    "result": json.dumps(
                        {**_SINGLE_MARKER, "display": _CHANGE["display"]}
                    ),
                },
                [7],
                id="a_result_with_no_marker",
            ),
            # The identity fields lead the blob, so they survive a clip to
            # invalid JSON: the card fetches its rows from the queue.
            pytest.param(
                {
                    "tool": "propose_many",
                    "result": '{"batch_id": "b-9", "change_type": "transaction.tag", '
                    '"title": "Tag a transaction", "count": 9, "items": [{"id": 12, '
                    '"display": [{"label": "Transaction", "value": "trunca',
                },
                ["b-9"],
                id="a_clipped_result_with_no_marker",
            ),
            pytest.param(
                {"tool": "propose", "result": "not json at all"}, [], id="no_change"
            ),
            pytest.param({"tool": "ledger", "result": "{...}"}, [], id="another_tool"),
        ],
    )
    def test_an_entry_becomes_the_cards_it_names(
        self, entry: dict[str, Any], drawn: list[int | str]
    ) -> None:
        cards = _from_trace({"args": "", **entry})
        assert [getattr(c, "_batch_id", None) or c._change_id for c in cards] == drawn
        titles = {7: "Categorize a transaction", "b-9": "Tag a transaction"}
        for card, identity in zip(cards, drawn, strict=True):
            assert titles[identity] in rendered(card)

    async def test_a_batch_kept_before_markers_reads_its_rows_from_the_queue(
        self,
    ) -> None:
        (card,) = _from_trace({"tool": "propose_many", "result": json.dumps(_BATCH)})
        assert card._batch_id == "b-1"

        async def fetch(batch_id: str) -> list[dict[str, Any]]:
            return _BATCH["items"]

        await card.refresh_from(fetch)
        assert "Approve all (2)" in rendered(card)


def test_a_user_bubble_with_a_handler_sends_its_message_again() -> None:
    """The replay control: same text again, one click."""

    def replays(bubble: ChatMessageBubble) -> list[Any]:
        return [
            node
            for node in walk(bubble)
            if getattr(node, "tooltip", None) == "Send this message again"
        ]

    seen: list[str] = []
    (button,) = replays(
        ChatMessageBubble(role="user", text="split this", on_replay=seen.append)
    )
    button.on_click(None)
    assert seen == ["split this"]

    assistant = ChatMessageBubble(role="assistant", text="hi", on_replay=seen.append)
    assert replays(assistant) == []
    assert replays(ChatMessageBubble(role="user", text="hi")) == []


def test_a_finished_answer_is_copied_whole_from_under_the_pointer() -> None:
    """The button sits by the model footer, invisible until the pointer is
    over the message; what the user said has nothing to copy."""

    def copies(bubble: ChatMessageBubble) -> list[IconCopyButton]:
        return [node for node in walk(bubble) if isinstance(node, IconCopyButton)]

    bubble = ChatMessageBubble(role="assistant")
    bubble.finalize("Done. Five rows.", {"model": "qwen"})
    (button,) = copies(bubble)
    assert button.get_text() == "Done. Five rows."

    seen = [button.opacity]
    for data in ("true", "false"):
        bubble.on_hover(SimpleNamespace(data=data))
        seen.append(button.opacity)
    assert seen == [0, 1, 0]

    assert copies(ChatMessageBubble(role="user", text="hi")) == []


class TestReplayRetention:
    """Sent images stay replayable in session memory - bounded, and
    cleared IN PLACE on eviction so bubble closures see them vanish."""

    def test_only_the_newest_turns_keep_their_images(self) -> None:
        retention = ReplayRetention(max_turns=2)
        first, second, third = ([{"name": name}] for name in ("a", "b", "c"))
        retention.retain(first)
        retention.retain(second)
        assert (first, second) == ([{"name": "a"}], [{"name": "b"}])

        retention.retain(third)
        assert (first, second) == ([], [{"name": "b"}])

    def test_a_text_only_turn_evicts_no_images(self) -> None:
        retention = ReplayRetention(max_turns=1)
        kept = [{"name": "a.png"}]
        retention.retain(kept)
        retention.retain([])

        assert kept == [{"name": "a.png"}]


def test_a_staged_images_chip_shows_the_image_itself() -> None:
    """A thumbnail you can click for full size, not just a filename."""
    chip = ChatPanel()._attachment_chip(
        {"media_type": "image/png", "data_b64": "aGk=", "name": "order.png"}
    )
    (image,) = found(chip, ft.Image)
    assert image.src_base64 == "aGk="
    assert "order.png" in rendered(chip)
    (opens,) = [
        n for n in walk(chip) if getattr(n, "tooltip", None) == "View full size"
    ]
    assert opens.on_click is not None
    assert any(getattr(n, "tooltip", None) == "Remove" for n in walk(chip))


class TestDrawnCards:
    """A card the assistant drew (``draw_card``) draws in the Flet chat
    too: the marker names it, the API gives its kind and payload."""

    _TREND = {
        "kind": "trend",
        "card": {
            "title": "Spending by month",
            "measure": "Spent",
            "unit": "money",
            "rows": [
                {"date": "2026-08-01", "value": 61_250},
                {"date": "2026-09-01", "value": 58_900},
            ],
        },
    }

    def _trace(self, *ids: str) -> list[dict[str, Any]]:
        return [
            {"tool": "run_code", "component": [{"kind": "chat_card", "id": i}]}
            for i in ids
        ]

    def test_the_last_drawn_card_is_the_answers(self) -> None:
        """One per answer, as the htmx thread draws it: a redraw (the first
        one fixed) replaces the card before it."""

        async def fetch(card_id: str) -> dict[str, Any] | None:
            return None

        cards = components_from_trace(
            self._trace("first", "fixed"), on_action=_noop_action, fetch_card=fetch
        )
        assert [c.card_id for c in cards if isinstance(c, DrawnCard)] == ["fixed"]

    async def test_a_chart_kind_draws_and_opens_larger(self) -> None:
        async def fetch(card_id: str) -> dict[str, Any] | None:
            return self._TREND

        drawn: list[bool] = []
        card = DrawnCard("abc", fetch, lambda: drawn.append(True))
        await card.load()
        assert card.visible
        assert drawn == [True]  # the thread follows it to its end
        assert any(isinstance(c, LineChartCard) for c in walk(card))
        assert "Spending by month" in rendered(card)
        assert card.on_click is not None

    @pytest.mark.parametrize("body", [None, {"kind": "table", "card": {"title": "T"}}])
    async def test_a_kind_without_a_drawing_or_a_gone_card_stays_absent(
        self, body: dict[str, Any] | None
    ) -> None:
        async def fetch(card_id: str) -> dict[str, Any] | None:
            return body

        card = DrawnCard("abc", fetch)
        await card.load()
        assert not card.visible


async def test_a_pick_moves_the_mark_and_leaves_the_picker_open() -> None:
    """Comparing two models, and switching twice, costs no reopen; a click
    outside is what closes it."""
    dialog = ModelPickerDialog(
        models=[
            {"model_id": "a-1", "title": "A One", "vendor": "acme"},
            {"model_id": "b-2", "title": "B Two", "vendor": "acme"},
        ],
        active_id="a-1",
        on_pick=_noop_action,
        on_close=_noop_action,
    )

    def marked() -> list[str]:
        """The rows drawn as the one in use."""
        rows = found(dialog._list_host, ft.Row)
        return [
            texts(row)[0]
            for row in rows
            if any(getattr(c, "name", None) == ft.Icons.CHECK for c in row.controls)
        ]

    assert dialog.modal is False
    before = marked()
    dialog.set_active("b-2")
    assert (before, marked()) == (["A One"], ["B Two"])
