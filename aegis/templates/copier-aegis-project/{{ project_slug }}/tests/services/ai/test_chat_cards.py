"""Cards the assistant draws in a reply: a chart, a ranking, a comparison
or a table, under the answer that talks about it.

The model authors data, never layout: a ``kind``
selects a template the app wrote, the kind's schema is checked when the assistant
draws it, and the payload is frozen so the card shows what the assistant computed
beside the sentence that says it. ``draw_card`` runs inside ``run_code``
so rows the assistant computed are never retyped; the cards drawn during a script
ride that script's trace entry as markers, which is what the settled
message draws from.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.tools import result_data
from app.services.ai.domains.chat import cards, redraw
from app.services.ai.domains.chat.cards import attach_cards, card_stage, draw_card
from app.services.ai.domains.chat.chart_cards import (
    EVERYTHING_ELSE,
    BarRow,
    PiePayload,
    TablePayload,
    TableRow,
)
from app.services.ai.domains.chat.user_memory import memory_user
from app.services.ai.models.chat_card import ChatCard
from tests._session import opens
from tests.services.ai._script import script_result

TREND = {
    "title": "Groceries by month, Apr - Sep 2026",
    "measure": "Spent",
    "rows": [
        {"date": "2026-04-01", "value": 61_250},
        {"date": "2026-05-01", "value": 58_900},
    ],
}


@pytest.fixture
def own_kinds(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """A kind registered here is gone after, from what is offered too."""
    monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
    monkeypatch.setattr(cards, "_KINDS", dict(cards._KINDS))
    yield
    monkeypatch.undo()
    cards._offer()


async def _drawn(
    kind: str, payload: Any, heard: bool = False
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    with memory_user("0", conversation_id="conv-1"), card_stage(heard) as staged:
        result = result_data(await draw_card(kind, payload))
    return result, staged


class TestDrawing:
    @pytest.mark.asyncio
    async def test_a_card_is_stored_frozen_and_marked_for_the_turn(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
        result, staged = await _drawn("trend", TREND)

        assert result["kind"] == "trend"
        card = await async_db_session.get(ChatCard, result["id"])
        assert card is not None
        assert (card.conversation_id, card.kind) == ("conv-1", "trend")
        assert card.payload["rows"][0] == {"date": "2026-04-01", "value": 61_250.0}
        assert staged == [{"kind": "chat_card", "id": result["id"]}]

    @pytest.mark.asyncio
    async def test_a_card_drawn_is_told_to_whoever_watches(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A meeting bot watching her turn hears each card she draws."""
        from app.core.steps import drawing

        monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
        told: list[str] = []
        with drawing(told.append):
            result, _ = await _drawn("trend", TREND)
            refused, _ = await _drawn("radar", TREND)

        assert told == [result["id"]] and "error" in refused

    @pytest.mark.asyncio
    async def test_outside_a_turn_it_says_so(self) -> None:
        result = result_data(await draw_card("trend", TREND))
        assert "error" in result

    @pytest.mark.asyncio
    async def test_an_unknown_kind_names_the_real_ones(self) -> None:
        result, staged = await _drawn("radar", TREND)
        assert all(name in result["error"] for name in cards.kind_names())
        assert staged == []

    @pytest.mark.asyncio
    async def test_a_bad_payload_says_what_fits(self) -> None:
        result, staged = await _drawn("trend", {"title": "x"})
        # Every fault at once, and the shape that would have worked.
        assert "measure" in result["error"] and "rows" in result["error"]
        assert "{title: str" in result["error"]
        assert staged == []

    @pytest.mark.asyncio
    async def test_a_card_is_a_top_ten_not_a_dump(self) -> None:
        rows = [{"label": f"Payee {n}", "value": n} for n in range(11)]
        result, staged = await _drawn(
            "bar", {"title": "Top payees", "measure": "Spent", "rows": rows}
        )
        assert "at most 10" in result["error"]
        assert staged == []

    @pytest.mark.asyncio
    async def test_a_table_is_read_through_not_ranked(self) -> None:
        """Every component and its status runs past a top ten; a table
        still stops short of a dump."""

        def table(count: int) -> dict[str, Any]:
            rows = [{"label": f"Part {n}", "values": ["Healthy"]} for n in range(count)]
            return {"title": "Health", "columns": ["Part", "Status"], "rows": rows}

        drawn, _ = await _drawn("table", table(cards.TABLE_ROWS))
        assert "id" in drawn
        result, staged = await _drawn("table", table(cards.TABLE_ROWS + 1))
        assert f"at most {cards.TABLE_ROWS}" in result["error"]
        assert staged == []

    @pytest.mark.asyncio
    async def test_a_card_drawn_on_a_call_says_what_to_say_beside_it(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Told in her prompt alone, on a call she read every figure on the
        card out (13 of 17 carded answers, 2026-12-19): the card's own
        answer is the last thing she reads before she speaks. A typed
        answer's card says nothing of it."""
        monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))

        heard, _ = await _drawn("trend", TREND, heard=True)
        typed, _ = await _drawn("trend", TREND)

        assert "none of its figures" in heard["say"]
        assert "say" not in typed

    def test_a_script_is_shown_printing_the_cards_answer(self) -> None:
        """A script that drew and printed "drawn" never read the card's
        answer: a refused table was said to be on screen, and what to say
        beside a card went unseen in four carded answers of sixteen
        (2026-12-19). She writes what the example writes."""
        from app.services.ai.domains.chat.code_mode import SANDBOX_RULES

        assert "print(drawn)" in (draw_card.__doc__ or "")
        assert "printing what it answers" in " ".join(SANDBOX_RULES.split())

    @pytest.mark.asyncio
    async def test_a_card_with_no_rows_is_not_drawn(self) -> None:
        """Drawn before the lookup came back, a card is an empty frame
        under an answer that names six jobs."""
        result, staged = await _drawn(
            "table", {"title": "Jobs", "columns": ["Job", "Status"], "rows": []}
        )
        assert "no rows" in result["error"]
        assert staged == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("kind", ["bar", "pie"])
    async def test_a_chart_of_nothing_is_not_drawn(self, kind: str) -> None:
        """An idle worker's task counts are all 0: a chart of nothing is
        said in words, not drawn (2026-10-24)."""
        rows = [{"label": "Queued", "value": 0}, {"label": "Failed", "value": 0}]
        result, staged = await _drawn(
            kind, {"title": "Worker tasks", "measure": "Count", "rows": rows}
        )
        assert "every value is 0" in result["error"]
        assert staged == []
        flat = {"title": "Spend", "measure": "Spent", "before_label": "Aug"}
        result, _ = await _drawn(
            "compare", flat | {"before": 0, "after_label": "Sep", "after": 0}
        )
        assert "every value is 0" in result["error"]

    def test_a_pie_folds_its_smallest_slices_itself(self) -> None:
        """Refused at twelve categories, she wrote the same card a second
        time to fold them: a whole turn of the model for a sum (2026-12-22)."""

        def slices(count: int) -> list[tuple[str, float]]:
            rows = [BarRow(label=str(n), value=n) for n in range(1, count + 1)]
            pie = PiePayload(title="Spending", measure="Spent", rows=rows)
            return [(row.label, row.value) for row in pie.rows]

        # The palette has eight colours: a ninth slice would repeat one.
        assert slices(8) == [(str(n), n) for n in range(1, 9)]
        biggest = [(str(n), n) for n in range(12, 5, -1)]
        assert slices(12) == [*biggest, (EVERYTHING_ELSE, 1 + 2 + 3 + 4 + 5)]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kind", "figures"),
        [
            ("bar", {"rows": [{"label": "House", "value": 533_470.0}]}),
            ("bar", {"rows": [{"label": "House", "value": "5334.70"}]}),
            (
                "compare",
                {
                    "before_label": "Oct",
                    "before": 12.5,
                    "after_label": "Nov",
                    "after": 9,
                },
            ),
        ],
    )
    async def test_money_given_in_dollars_is_not_drawn(
        self, kind: str, figures: dict[str, Any]
    ) -> None:
        """Divided by 100 first, every money card of a call was drawn 100
        times too small (2026-12-22). A whole number of dollars is a float
        all the same."""
        payload = {"title": "Balances", "measure": "Balance", **figures}
        result, staged = await _drawn(kind, payload)

        assert "never divided by 100" in result["error"]
        assert staged == []

    @pytest.mark.asyncio
    async def test_a_share_is_a_fraction_all_it_likes(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(cards, "get_async_session", opens(async_db_session))
        rows = [{"label": "Rent", "value": 43.1}]
        payload = {
            "title": "Share",
            "measure": "Share",
            "unit": "percent",
            "rows": rows,
        }
        result, _ = await _drawn("bar", payload)

        assert "id" in result

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("own_kinds")
    async def test_a_service_adds_a_kind_that_looks_its_own_data_up(self) -> None:
        """Registered beside a service's tools: offered in the tool's
        description, and what it looked up handed back to answer from."""

        class Ask(BaseModel):
            case: str

        class Kept(BaseModel):
            title: str

        async def prepare(ask: Ask) -> Kept:
            return Kept(title=ask.case.title())

        cards.register_kind(
            "folder",
            Ask,
            rows=0,
            stored=Kept,
            prepare=prepare,
            lookup=cards.Lookup("find_folder", "This folder is drawn."),
        )
        offered = f"- folder: {{case: str}} {cards.LOOKS_UP}"
        assert offered in (draw_card.__doc__ or "")
        result, _ = await _drawn("folder", {"case": "renewal"})
        assert result["card"] == {"title": "Renewal"}

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("own_kinds")
    async def test_a_kind_that_follows_its_subject_is_drawn_again(
        self, async_db_session: AsyncSession
    ) -> None:
        """Up while what it shows changes: kept as it stands now, and as it
        was once its subject is gone."""

        class Ask(BaseModel):
            case: str

        class Kept(BaseModel):
            title: str
            done: int

        done = {"renewal": 3}

        async def prepare(ask: Ask) -> Kept:
            if ask.case not in done:
                raise ValueError("gone")
            return Kept(title=ask.case, done=done[ask.case])

        cards.register_kind(
            "folder",
            Ask,
            rows=0,
            stored=Kept,
            prepare=prepare,
            again=lambda card: {"case": card.title},
        )
        result, _ = await _drawn("folder", {"case": "renewal"})
        row = await cards.stored_card(result["id"])
        assert row is not None

        done["renewal"] = 4
        now = await cards.as_it_stands(row)
        assert now is not None
        again = await cards.redrawn(async_db_session, row.id, now)
        assert again.payload == {"title": "renewal", "done": 4}
        del done["renewal"]
        assert await cards.as_it_stands(again) is None

    @pytest.mark.asyncio
    @pytest.mark.usefixtures("own_kinds")
    async def test_a_card_a_read_drew_says_what_is_on_it(self) -> None:
        """Told only that it was drawn, she answered against the card beside
        her: come to by another read she had not seen it, and a script that
        made the read printed two fields of it (2026-12-23)."""
        pytest.importorskip("pydantic_ai")
        from app.services.ai.domains.chat.chat_kit.run_code_guard import (
            with_lookup_drawn,
        )

        class Ask(BaseModel):
            case: str

        class Kept(BaseModel):
            title: str

        async def prepare(ask: Ask) -> Kept:
            return Kept(title=ask.case)

        cards.register_kind(
            "folder",
            Ask,
            rows=0,
            stored=Kept,
            prepare=prepare,
            lookup=cards.Lookup("case", "Drawn.", also={"asks": dict}),
        )
        asked = {"case": "renewal"}
        with memory_user("0", conversation_id="conv-1"), cards.card_stage():
            read = await with_lookup_drawn(script_result("case", {}, asked))
            led = await with_lookup_drawn(script_result("asks", asked))

        for result in (read, led):
            assert result.return_value["card"] == {"title": "renewal"}

    def test_a_read_of_no_one_card_does_not_hide_the_one_before(self) -> None:
        lookup = cards.Lookup("case", "", also={"asks": lambda answer: answer})

        assert lookup.asked([("asks", {}, {"case": 3}), ("asks", {}, None)]) == {
            "case": 3
        }

    def test_a_lookup_is_asked_by_its_own_read_before_another(self) -> None:
        """A read that comes to a card by its answer draws it only where the
        card's own read was not made."""
        folder = cards.Lookup(
            "find_folder",
            "Drawn.",
            also={"open_folders": lambda a: {"case": a[0]} if len(a) == 1 else None},
        )
        listed = ("open_folders", {}, ["renewal"])

        assert folder.asked([listed]) == {"case": "renewal"}
        assert folder.asked([("open_folders", {}, ["a", "b"])]) is None
        assert folder.asked([("elsewhere", {}, None)]) is None
        found = ("find_folder", {"case": "passport"}, None)
        assert folder.asked([found, listed]) == {"case": "passport"}

    def test_every_kind_is_in_the_tools_own_description(self) -> None:
        for name in cards.kind_names():
            assert f"- {name}" in (draw_card.__doc__ or "")

    def test_its_example_call_runs_in_code_mode(self) -> None:
        """Code mode's tools take keywords only: an example passing kind and
        payload by position is copied as written and refused ("does not
        accept positional arguments"), a retry per card."""
        import ast
        import re

        calls = re.findall(r"await (draw_card\(.*\))", draw_card.__doc__ or "")
        assert calls
        for call in calls:
            parsed = ast.parse(call, mode="eval").body
            assert isinstance(parsed, ast.Call) and not parsed.args, call

    @pytest.mark.parametrize(
        ("column", "figures"),
        [
            ([1_800, -2.5], True),
            (["$1,800.00", "-25%", "(12.5)", "3k"], True),
            (["$5", "—", "n/a", ""], True),  # a blank does not decide
            (["$5", "about $6"], False),
            (["", "-"], False),
            ([], False),
        ],
    )
    def test_a_column_of_figures_is_told_from_one_of_words(
        self, column: list[Any], figures: bool
    ) -> None:
        """Figures sit right, to compare; words read left and wrap."""
        rows = [TableRow(label="a", values=["words", value]) for value in column]

        table = TablePayload(title="t", columns=["Payee", "Is", "Spent"], rows=rows)

        assert table.figures == [False, figures]

    def test_a_table_names_its_label_column_or_leaves_it_unnamed(self) -> None:
        """Columns naming only the values (the shape a model keeps writing)
        draw with the label column unnamed, not a refusal and a second
        round trip; any other count is still refused."""
        named = TablePayload(
            title="t",
            columns=["Payee", "Spent", "Count"],
            rows=[{"label": "a", "values": [1, 2]}],
        )
        unnamed = TablePayload(
            title="t",
            columns=["Spent", "Count"],
            rows=[{"label": "a", "values": [1, 2]}],
        )
        assert named.columns == ["Payee", "Spent", "Count"]
        assert unnamed.columns == ["", "Spent", "Count"]
        with pytest.raises(ValueError, match="values"):
            TablePayload(
                title="t",
                columns=["Payee", "Spent"],
                rows=[{"label": "a", "values": [1, 2, 3]}],
            )


class TestTheTrail:
    def test_drawn_cards_ride_the_entry_that_finished(self) -> None:
        """The entry is the finishing call's (``record_tool_result``), not
        whichever is last: two run at once finish in any order."""
        drew: dict[str, Any] = {"tool": "run_code", "result": "ok"}
        trace = [drew, {"tool": "run_code"}]
        drawn = [{"kind": "chat_card", "id": "abc"}]

        attach_cards(drew, drawn)

        assert drew["component"] == [{"kind": "chat_card", "id": "abc"}]
        assert "component" not in trace[1]
        assert drawn == []  # drained: the next script starts clean

    def test_nothing_drawn_leaves_the_trace_alone(self) -> None:
        entry: dict[str, Any] = {"tool": "run_code", "result": "ok"}
        attach_cards(entry, [])
        assert "component" not in entry


def test_it_is_a_tool_an_agent_can_be_granted() -> None:
    from app.core.tools import get_tool

    tool = get_tool("draw_card")
    # It shows what the script computed and changes nothing: a read, so it
    # runs inside run_code beside the code that computed the rows.
    assert tool is not None and tool.effect == "read"


def test_only_a_heard_turn_with_no_card_staged_is_undrawn() -> None:
    """``undrawn``: what a script that drew nothing is told, on a turn
    said aloud. A script that drew, or a typed turn, is told nothing."""
    assert cards.undrawn() is None  # no turn
    with cards.card_stage():
        assert cards.undrawn() is None
    with cards.card_stage(heard=True) as staged:
        assert cards.undrawn() == cards.UNDRAWN
        assert not cards.drew()
        staged.append({"kind": cards.MARKER, "id": "c1"})
        assert cards.undrawn() is None and cards.drew()


class TestDrawnBefore:
    """A card drawn earlier in the conversation (a call is one) goes back up
    as it was saved (``drawn_cards``)."""

    @pytest.fixture(autouse=True)
    def database(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for module in (cards, redraw):
            monkeypatch.setattr(module, "get_async_session", opens(async_db_session))

    @pytest.mark.queryspy(allow_n_plus_one=True)  # listed twice, by design
    async def test_this_conversations_cards_are_listed_newest_first(self) -> None:
        await _drawn("trend", TREND)
        await _drawn("trend", TREND | {"title": "Bugs by week"})

        with memory_user("0", conversation_id="conv-1"):
            listed = result_data(await redraw.drawn_cards())
        with memory_user("0", conversation_id="conv-2"):
            elsewhere = result_data(await redraw.drawn_cards())

        assert [c["title"] for c in listed["cards"]] == [
            "Bugs by week",
            TREND["title"],
        ]
        assert elsewhere["cards"] == []

    @pytest.mark.queryspy(allow_n_plus_one=True)  # listed twice, by design
    async def test_one_is_put_back_up_without_being_drawn_again(
        self, async_db_session: AsyncSession
    ) -> None:
        from app.core.steps import drawing

        first, _ = await _drawn("trend", TREND)
        await _drawn("trend", TREND | {"title": "Bugs by week"})
        told: list[str] = []

        with (
            memory_user("0", conversation_id="conv-1"),
            card_stage(heard=True) as staged,
            drawing(told.append),
        ):
            shown = result_data(await redraw.drawn_cards("groceries trend"))

        # A copy under its own id, drawn from what was saved.
        copy = await async_db_session.get(ChatCard, shown["id"])
        kept = await async_db_session.get(ChatCard, first["id"])
        assert shown["id"] != first["id"] and shown["say"]
        assert copy.payload == kept.payload
        assert staged == [{"kind": "chat_card", "id": copy.id}]
        assert told == [copy.id]
        with memory_user("0", conversation_id="conv-1"):
            listed = result_data(await redraw.drawn_cards())
        assert len(listed["cards"]) == 2

    async def test_nothing_is_shown_where_no_card_can_be_seen(self) -> None:
        await _drawn("trend", TREND)

        with memory_user("0", conversation_id="conv-1"):
            refused = result_data(await redraw.drawn_cards("trend"))

        assert "error" in refused

    async def test_no_match_says_what_there_is(self) -> None:
        await _drawn("trend", TREND)

        with memory_user("0", conversation_id="conv-1"), card_stage() as staged:
            refused = result_data(await redraw.drawn_cards("velocity"))

        assert TREND["title"] in refused["error"] and staged == []
