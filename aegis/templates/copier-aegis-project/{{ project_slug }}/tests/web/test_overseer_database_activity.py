"""Overseer > Database's live sections: what was slow or locked and where in
the code (Slow & locked), and the transactions open now, each ended or its
container restarted (Transactions)."""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from lxml.html import HtmlElement
import pytest

from app.components.web_frontend import (
    overseer_container,
    overseer_database,
)
from app.core import db_activity, series
from app.core.cache import get_cache
from app.core.config import settings
from app.services.system import (
    db_transactions,
)
from tests import _db_activity as activity
from tests.web import database_page
from tests.web.database_page import database_tab
from tests.web.dom import none, one, select, table_text, text
from tests.web.overseer import sent_html

postgres, sqlite = database_page.postgres, database_page.sqlite


# The worker's container and its page, by its hostname
# (``db_transactions.containers``).
WORKER = "app-worker-system-1"


@pytest.fixture
async def kept(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """A lock failure in the worker's container, from a process whose name
    is no page's (only its container says where it ran), and a slow
    transaction elsewhere this hour, and one five hours back."""
    await get_cache().invalidate(db_activity.KEY)
    locked = activity.event(
        "app/services/ai/jobs.py:40 in score", seconds=None, kind="locked", ago=5
    )
    await activity.kept(
        locked | {"process": "taskiq:12", "host": "worker-host"},
        activity.event(
            "app/services/ai/chat.py:88 in stream_turn",
            seconds=34.2,
            process="webserver:7",
            ago=30,
        ),
        activity.event(
            "app/services/payment/health.py:38 in check",
            seconds=3.0,
            process="scheduler:3",
            ago=5 * 3600,
        ),
    )
    monkeypatch.setattr(
        db_transactions,
        "containers",
        AsyncMock(
            return_value={
                "worker-host": db_transactions.SampledContainer("worker", WORKER)
            }
        ),
    )
    yield
    await get_cache().invalidate(db_activity.KEY)


def _activity(client: TestClient, query: str = "") -> str:
    return database_tab(client, "activity" + (f"?{query}" if query else ""))


def _codes(html: str, table: str) -> list[str]:
    return [row["Code"].split(" in ")[0] for row in table_text(html, f"{table} table")]


@pytest.mark.usefixtures("kept")
class TestActivity:
    def test_slow_transactions_and_lock_waits_name_their_caller(
        self, sqlite: TestClient
    ) -> None:
        rows = [
            text(r)
            for r in select(_activity(sqlite), "#database-activity-rows tbody tr")
        ]
        assert len(rows) == 2  # the last hour, by default
        assert (
            "Locked" in rows[0] and "taskiq:12" in rows[0] and "jobs.py:40" in rows[0]
        )
        assert "Held 34s" in rows[1] and "chat.py:88 in stream_turn" in rows[1]

    def test_by_code_the_longest_held_first(self, sqlite: TestClient) -> None:
        html = _activity(sqlite)
        assert _codes(html, "#database-activity-groups") == [
            "app/services/ai/chat.py:88",
            "app/services/ai/jobs.py:40",
        ]
        first = text(select(html, "#database-activity-groups tbody tr")[0])
        assert "34s" in first and "webserver" in first

    def test_each_table_is_headed(self, sqlite: TestClient) -> None:
        html = _activity(sqlite)
        assert text(one(html, "#database-activity-groups h3")) == "By code"
        assert text(one(html, "#database-activity-rows h3")) == "Each, newest first"

    def test_reads_like_logs_and_copies_the_process_and_code(
        self, sqlite: TestClient
    ) -> None:
        html = _activity(sqlite)
        _reads_like_logs(html, "#database-activity-rows")
        _reads_like_logs(html, "#database-activity-groups")
        locked = select(html, "#database-activity-rows tbody tr")[0]
        assert _copies(locked) == ["taskiq:12", "app/services/ai/jobs.py:40 in score"]

    def test_the_container_charts_windows_reach_further_back(
        self, sqlite: TestClient
    ) -> None:
        html = _activity(sqlite)
        chips = select(html, "#database-activity input[name=window]")
        assert [int(c.get("value")) for c in chips] == [
            seconds for seconds, _ in series.HISTORY_WINDOWS
        ]
        assert (
            one(html, "#database-activity input[name=window][checked]").get("value")
            == "3600"
        )
        wider = _activity(sqlite, "window=21600")
        assert "payment/health.py:38" in text(one(wider, "#database-activity-rows"))

    def test_only_the_windows_it_keeps_are_offered(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(
            settings.__dict__, "DATABASE_ACTIVITY_RETENTION_SECONDS", 86400
        )
        chips = select(_activity(sqlite), "#database-activity input[name=window]")
        assert int(chips[-1].get("value")) == 86400

    @pytest.mark.parametrize(
        ("query", "codes"),
        [
            ("kind=locked", ["app/services/ai/jobs.py:40"]),
            ("q=stream_turn", ["app/services/ai/chat.py:88"]),
            ("q=webserver", ["app/services/ai/chat.py:88"]),
            (f"container={WORKER}", ["app/services/ai/jobs.py:40"]),
            ("service=worker", ["app/services/ai/jobs.py:40"]),
            ("service=server", ["app/services/ai/chat.py:88"]),
            ("app_service=payment&window=21600", ["app/services/payment/health.py:38"]),
        ],
    )
    def test_filters_narrow_the_rows_and_the_groups(
        self, sqlite: TestClient, query: str, codes: list[str]
    ) -> None:
        """Kind, the Services picker Logs and Errors share (where it ran,
        in which container, whose code it is), and any text it shows."""
        html = _activity(sqlite, query)
        assert _codes(html, "#database-activity-groups") == codes
        assert _codes(html, "#database-activity-rows") == codes

    def test_nothing_in_the_window_says_so(self, postgres: TestClient) -> None:
        html = _activity(postgres, "kind=self_wait")
        assert "Nothing slow or locked in the last hour" in text(
            one(html, "#database-activity")
        )

    def test_it_stays_live_with_its_filters(self, sqlite: TestClient) -> None:
        stream = one(
            _activity(sqlite, "kind=locked"), "#database-activity [sse-connect]"
        )
        url = stream.get("sse-connect")
        assert url.startswith(overseer_database.ACTIVITY_EVENTS)
        assert "kind=locked" in url and "window=3600" in url

    async def test_the_stream_sends_what_the_filters_keep(self) -> None:
        query = {"kind": "locked", "window": "3600"}
        sent = await sent_html(overseer_database.activity_events(query, max_frames=1))
        shown = sent[overseer_database.ACTIVITY_EVENT]
        assert "jobs.py:40" in shown and "chat.py:88" not in shown


def _row(**changes: Any) -> dict[str, Any]:
    return {
        "pid": None,
        "process": "worker:268",
        "code": "app/services/ai/jobs.py:44 in analyze_sentiment_job",
        "container": "app-worker-system-1",
        "state": "Holds the write lock",
        "seconds": 361.0,
        "wait": None,
        "blocked_by": [],
        "query": "",
        "trouble": True,
    } | changes


def _transactions(
    monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], postgres: bool
) -> None:
    async def current() -> dict[str, Any]:
        return {"rows": rows, "postgres": postgres}

    monkeypatch.setattr(db_transactions, "current", current)


def _reads_like_logs(html: str, section: str) -> None:
    """Rows as Logs draws them: on the page, not a card; fixed columns, so
    no name wraps; dense hairline rows a click opens."""
    none(html, f"{section} section")
    table = one(html, f"{section} table")
    assert "table-fixed" in (table.get("class") or "")
    assert select(table, "colgroup col")
    assert one(table, "tbody").get("x-on:click")  # ``opens_rows``
    for row in select(table, "tbody tr"):
        assert "log-row" in (row.get("class") or "")


def _copies(row: HtmlElement) -> list[str | None]:
    return [button.get("data-copy") for button in select(row, "[data-copy]")]


class TestTransactions:
    def test_sqlite_names_the_holder_marks_it_and_restarts_its_container(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SQLite cannot end another process's transaction: its container
        restarts, through the Restart every container row has."""
        quick = _row(process="webserver:7", container=None, seconds=1.5, trouble=False)
        _transactions(monkeypatch, [_row(), quick], postgres=False)
        held, short = select(
            database_tab(sqlite, "transactions"), "#database-transactions tbody tr"
        )
        assert "worker:268" in text(held) and "analyze_sentiment_job" in text(held)
        assert one(held, "[data-open-for] [data-tone]").get("data-tone") == "error"
        restart = one(held, "button[hx-get]")
        assert restart.get("hx-get") == overseer_container.RESTART.format(
            name="app-worker-system-1"
        )
        assert restart.get("data-write") is not None  # ``operator_refusal``
        none(short, "button[hx-get]")
        assert one(short, "[data-open-for] [data-tone]").get("data-tone") != "error"

    def test_postgres_shows_every_connection_and_ends_one(
        self, postgres: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rows = [
            _row(pid=41, code="", container=None, state="idle in transaction"),
            _row(
                pid=42,
                code="",
                container=None,
                state="active",
                seconds=0.5,
                trouble=False,
                blocked_by=[41],
                wait="Lock: transactionid",
                query="UPDATE llm_model SET name = $1",
            ),
        ]
        _transactions(monkeypatch, rows, postgres=True)
        html = database_tab(postgres, "transactions")
        holder, waiter = select(html, "#database-transactions tbody tr")
        end = one(holder, "button[hx-get]")
        assert end.get("hx-get") == overseer_database.END_CONFIRM.format(pid=41)
        assert end.get("data-write") is not None  # ``operator_refusal``
        assert "41" in text(one(waiter, "[data-blocked-by]"))
        assert "UPDATE llm_model" in text(waiter)
        assert "2 connections" in text(one(html, "#database-transactions"))

    def test_postgres_reads_like_logs_and_copies_the_whole_statement(
        self, postgres: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The Query cell is one line cut at the edge; opened, the whole
        statement as SQL; its copy takes the whole of it, as do Process's
        and PID's."""
        statement = (
            "SELECT id, name FROM llm_model WHERE name = $1 " + "AND 1 = 1 " * 40
        )
        row = _row(pid=41, process="pg_dump", code="", container=None, query=statement)
        _transactions(monkeypatch, [row], postgres=True)
        html = database_tab(postgres, "transactions")
        _reads_like_logs(html, "#database-transactions")
        (held,) = select(html, "#database-transactions tbody tr")
        assert _copies(held) == ["41", "pg_dump", statement]
        assert held.get("data-row") == "transaction:41"  # stays open (app.js)
        process = one(held, "[data-process]")
        assert "whitespace-nowrap" in (process.get("class") or "")
        assert process.get("title") == "pg_dump"
        query = one(held, "[data-query]")
        assert "log-line" in (one(query, "[data-query-line]").get("class") or "")
        assert select(query, ".log-trace .highlight")  # highlighted as SQL

    def test_sqlite_copies_the_process_container_and_code(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _transactions(monkeypatch, [_row()], postgres=False)
        html = database_tab(sqlite, "transactions")
        _reads_like_logs(html, "#database-transactions")
        (held,) = select(html, "#database-transactions tbody tr")
        assert _copies(held) == [
            "worker:268",
            "app-worker-system-1",
            "app/services/ai/jobs.py:44 in analyze_sentiment_job",
        ]

    def test_nothing_held_says_so(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _transactions(monkeypatch, [], postgres=False)
        assert "Nothing" in text(
            one(database_tab(sqlite, "transactions"), "#database-transactions")
        )

    async def test_the_stream_sends_the_table(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _transactions(monkeypatch, [_row()], postgres=False)
        sent = await sent_html(overseer_database.events(max_frames=1))
        assert "worker:268" in sent[overseer_database.EVENT]

    def test_ending_a_connection_confirms_first(self, postgres: TestClient) -> None:
        dialog = postgres.get(overseer_database.END_CONFIRM.format(pid=41)).text
        form = one(dialog, "[hx-post]")
        assert form.get("hx-post") == overseer_database.END_API.format(pid=41)
