"""The Overseer Database page: the Flet database modal's tabs, Activity included."""

from collections.abc import AsyncIterator, Generator
from datetime import UTC, datetime
import json
from typing import Any
from unittest.mock import AsyncMock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from lxml.html import HtmlElement
import pytest

from app.components.web_frontend import (
    overseer_container,
    overseer_database,
    overseer_database_browser,
    overseer_database_saved,
    overseer_zoom,
)
from app.core import db_activity, exposure, series
from app.core.cache import get_cache
from app.core.config import settings
from app.core.ontology import Kind, current
from app.core.ontology.model import ObjectNode
from app.core.untrusted import FORMULA
from app.services.system import (
    db_filters,
    db_query,
    db_rows,
    db_transactions,
    db_trend,
)
from app.services.system.models import ComponentStatus
from app.services.system.service_pieces import Piece
from app.services.system.ui import registry_key
from tests import _db_activity as activity
from tests._audit import recording
from tests._ontology import model_of
from tests.web.dom import none, one, select, table_rows, table_text, text
from tests.web.overseer import sign_in, status_with

POSTGRES: dict[str, Any] = {
    "implementation": "postgresql",
    "version_short": "16.4",
    "url": "postgresql+asyncpg://app:s3cret@postgres:5432/app",
    "table_count": 2,
    "total_rows": 1234,
    "database_size_human": "8 MB",
    "active_connections": 3,
    "pg_settings": {"max_connections": 100, "work_mem": "4MB", "wal_level": "replica"},
    "connection_pool_size": 5,
    "total_indexes": 4,
    "total_foreign_keys": 1,
    "largest_table": {"name": "user", "rows": 1200},
    "table_schemas": [
        {
            "name": "user",
            "rows": 1200,
            "columns": [
                {
                    "name": "id",
                    "type": "INTEGER",
                    "nullable": False,
                    "primary_key": True,
                },
                {"name": "email", "type": "VARCHAR", "nullable": False},
            ],
            "indexes": [
                {"name": "ix_user_email", "columns": ["email"], "unique": True}
            ],
            "foreign_keys": [],
        },
    ],
    "migrations": [
        {
            "revision": "abcdef1234567890",
            "description": "create user",
            "is_current": True,
            "file_mtime": 0,
            "file_path": "alembic/versions/abcdef.py",
            "content": "def upgrade():\n\n    pass",
        },
    ],
}

SQLITE: dict[str, Any] = {
    "implementation": "sqlite",
    "version": "3.45.0",
    "url": "sqlite+aiosqlite:///./data/app.db",
    "file_size_human": "120 KB",
    "connection_pool_size": 1,
    "wal_enabled": True,
    "pragma_settings": {"journal_mode": "wal", "foreign_keys": True, "synchronous": 1},
    "comprehensive_pragma": {"page_size": 4096, "db_efficiency": 97.5},
}


def _client(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, metadata: dict[str, Any]
) -> TestClient:
    database = ComponentStatus(name="database", message="Connected", metadata=metadata)
    sign_in(app, monkeypatch, status_with(database))
    return TestClient(app)


@pytest.fixture
def postgres(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    with _client(app, monkeypatch, POSTGRES) as client:
        yield client


@pytest.fixture
def sqlite(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Generator[TestClient]:
    with _client(app, monkeypatch, SQLITE) as client:
        yield client


def _get(client: TestClient, tab: str = "") -> str:
    response = client.get("/overseer/components/database" + (f"/{tab}" if tab else ""))
    assert response.status_code == 200
    return response.text


def _figures(html: str) -> dict[str, str]:
    return {
        text(one(cell, "dt")): text(one(cell, "dd"))
        for cell in select(html, "#database-figures > div")
    }


class TestSections:
    def test_its_sections_with_overview_first(self, postgres: TestClient) -> None:
        """The engine's own parameters (Engine), then the runtime sections, then
        the app settings its code reads (Settings)."""
        html = _get(postgres)
        assert [text(a) for a in select(html, "#overseer-subnav nav a")] == [
            "Overview",
            "Tables",
            "Query",
            "Migrations",
            "Engine",
            "Slow & locked",
            "Transactions",
            "Audit",
            "Container",
            "Logs",
            "Settings",
        ]
        assert text(one(html, "#overseer-subnav h2")) == "Database"
        assert "PostgreSQL 16.4" in text(one(html, "#overseer-subnav"))

    def test_unknown_section_is_404(self, postgres: TestClient) -> None:
        assert postgres.get("/overseer/components/database/nope").status_code == 404


class TestOverview:
    def test_postgres_figures(self, postgres: TestClient) -> None:
        figures = _figures(_get(postgres))
        assert figures["Total rows"] == "1,234"
        assert figures["Database size"] == "8 MB"
        assert figures["Connections"] == "3 / 100"

    def test_url_points_at_localhost_and_hides_the_password(
        self, postgres: TestClient
    ) -> None:
        url = text(one(_get(postgres), "#database-url code"))
        assert "@localhost:5432" in url
        assert "s3cret" not in url

    def test_sqlite_figures(self, sqlite: TestClient) -> None:
        figures = _figures(_get(sqlite))
        assert figures["Database size"] == "120 KB"
        assert figures["Connections"] == "1"


TABLES = overseer_database_browser.TABLES_URL
QUERY = overseer_database_browser.QUERY_URL


def _tab(client: TestClient, table: str, tab: str = "") -> str:
    query = f"?table={table}" + (f"&tab={tab}" if tab else "")
    response = client.get(TABLES + query)
    assert response.status_code == 200
    return response.text


class TestTables:
    """Everything about a table in one place, the whole width its own: the
    table's Rows, Schema and Relationships as tabs, and beside them the
    table picked, opening to the schema's tables to pick another."""

    def test_the_picker_opens_to_the_tables_under_their_schema(
        self, postgres: TestClient
    ) -> None:
        html = _get(postgres, "tables")
        assert one(html, "[data-width]").get("data-width") == "workspace"
        picker = one(html, "#database-table [data-tables-picker] details")
        assert text(one(picker, "summary")) == "user"
        assert "public" in text(one(picker, "[data-schema]"))
        listed = one(picker, "[data-tables-list]")
        search = one(picker, "input[data-filter]")  # app.js, no request
        assert listed.get("id") and search.get("data-filter") == f"#{listed.get('id')}"
        link = one(listed, f'a[href="{TABLES}?table=user"]')
        assert link.get("hx-target") == "#database-table"
        assert "1,200" in text(link)
        assert link.get("aria-current") == "page"  # the table open

    def test_a_table_opens_on_its_tabs(self, postgres: TestClient) -> None:
        pytest.importorskip("app.models.user")
        html = _tab(postgres, "user")
        tabs = select(
            html, "#database-table [role=tablist] > a:not([data-query-table])"
        )
        assert [text(a) for a in tabs] == ["Rows", "Schema", "Relationships"]
        assert tabs[0].get("aria-current") == "page"
        query = one(html, "#database-table a[data-query-table]")
        assert query.get("href") == f"{QUERY}?table=user"
        assert tabs[1].get("href") == f"{TABLES}?table=user&tab=schema"
        assert tabs[1].get("hx-target") == "#database-table"

    def test_its_schema_is_its_create_statement(self, postgres: TestClient) -> None:
        sql = text(one(_tab(postgres, "user", "schema"), "#database-table pre"))
        assert "email VARCHAR NOT NULL," in sql
        assert "PRIMARY KEY (id)" in sql
        assert "CREATE UNIQUE INDEX ix_user_email ON user (email);" in sql

    def test_its_relationships_are_drawn_as_the_map_draws(
        self, sqlite: TestClient
    ) -> None:
        """The map's own nodes and lines (overseer_map, across): the tables
        pointing at it on the left, it in the middle, each a node with its
        keys on hover, leading to that table's relationships."""
        pytest.importorskip("app.models.user")
        user = db_rows.table_of("user")
        assert user is not None
        _, into = db_rows.keys(user)
        if not into:
            pytest.skip("nothing points at the user table in this stack")
        html = _tab(sqlite, "user", "relationships")
        one(html, "#database-table [data-map][data-across]")
        one(html, '[data-node="user"]')
        other = one(html, f'[data-node="{into[0].table}"]')
        assert f"{into[0].table}.{into[0].columns[0]}" in text(
            one(other, "[data-hint]")
        )
        title = one(other, "a[data-title]")
        assert title.get("href") == f"{TABLES}?table={into[0].table}&tab=relationships"
        assert title.get("hx-target") == "#database-table"  # as its tabs do
        one(html, f'path[data-link][data-from="{into[0].table}"][data-to="user"]')
        # Each line says what its keys do, as the models declare them.
        said = [text(hint) for hint in select(html, "[data-line-hint]")]
        assert any(f"{into[0].table}.{into[0].columns[0]}" in s for s in said)
        assert all(" to one" in s and "on delete" in s for s in said)
        # ... and, at a glance, on the line itself.
        labels = [text(label) for label in select(html, "[data-line-label]")]
        assert labels and all(":1" in label or "keys" in label for label in labels)

    def test_a_table_names_its_owner_leading_to_it_on_the_map(
        self, sqlite: TestClient
    ) -> None:
        """The part owning it, as the ontology reads it, on its header and
        its node; a service leads to itself opened up on Overseer's map."""
        listed = set(db_rows.tables())
        owned = next(
            (
                (n.name, n.owner.partition(":")[2])
                for n in current().nodes
                if n.kind is Kind.OBJECT
                and n.name in listed
                and (n.owner or "").startswith("service:")
            ),
            None,
        )
        if owned is None:
            pytest.skip("no table a service owns in this stack")
        table, part = owned
        owner = one(
            _tab(sqlite, table, "schema"), "#database-table a[data-table-owner]"
        )
        assert text(owner) == part
        service = registry_key("services", part.partition(".")[0])
        assert owner.get("href") == overseer_container.zoom_url(service)
        html = _tab(sqlite, table, "relationships")
        assert text(one(html, f'[data-node="{table}"] [data-badge]')) == part

    def test_a_table_says_how_its_rows_changed_today(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Beside its count in the picker, and in its rows' summary: the
        change since the day's first count (``db_trend``)."""
        table = db_rows.tables()[0]
        listed = {"name": table, "rows": 112, "columns": [{"name": "id"}]}
        morning = datetime(2026, 10, 15, 0, 5, tzinfo=UTC)

        async def kept(**_: object) -> dict[str, Any]:
            return {table: (100, morning)}

        monkeypatch.setattr(db_trend, "baselines", kept)
        with _client(
            app, monkeypatch, POSTGRES | {"table_schemas": [listed]}
        ) as client:
            picked = one(
                _tab(client, table, "schema"), f'[data-tables-list] a[href$="={table}"]'
            )
            assert text(one(picked, "[data-trend]")) == "+12 today"
            summary = text(
                one(_tab(client, table, "rows"), 'nav[aria-label="Pagination"]')
            )
            assert "+12 today" in summary

    def test_a_table_on_the_map_opens_its_tables_page(self) -> None:
        """Where a service opened up names a table one of its pieces holds,
        the table opens on Tables, there among its relationships."""
        table = db_rows.tables()[0]
        held = ObjectNode(name=table, module="app.pieces", class_name="Held")
        piece = Piece("piece:data", "Data", "data", ("app.pieces",), ("app/pieces.py",))
        hanging = overseer_zoom._hanging(model_of([held]))
        node = overseer_zoom._piece(piece, hanging, overseer_zoom._tables(hanging))
        url = f"{TABLES}?table={table}&tab=relationships"
        assert {"name": table, "url": url} in node["holds"]

    def test_a_table_the_models_do_not_declare_opens_on_its_schema(
        self, app: FastAPI, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Its rows are not read (``db_rows`` reads the models' tables)."""
        legacy = {"name": "legacy", "rows": 3, "columns": [{"name": "id"}]}
        metadata = POSTGRES | {"table_schemas": [legacy]}
        with _client(app, monkeypatch, metadata) as client:
            html = _tab(client, "legacy")
            assert "CREATE TABLE IF NOT EXISTS legacy" in text(one(html, "pre"))
            one(_tab(client, "legacy", "rows"), "[data-unread]")

    def test_an_unknown_table_is_not_found(self, sqlite: TestClient) -> None:
        assert sqlite.get(f"{TABLES}?table=nope").status_code == 404


class TestRows:
    """A table's Rows tab, read like Logs: one row of controls, then a flat
    scroller that takes the rest of the pane, paged by the table's key.
    Read from the suite's own database (``SessionLocal``, every table
    created)."""

    def test_a_table_reads_like_the_logs(self, sqlite: TestClient) -> None:
        html = _get(sqlite, "tables")
        assert one(html, "#database-rows [data-scroll]") is not None
        assert select(html, "[data-rows] thead th")

    def test_a_secret_never_reaches_the_page(self, sqlite: TestClient) -> None:
        pytest.importorskip("app.models.user")  # the auth service's table
        first = table_rows(_tab(sqlite, "user"), "[data-rows]")[0]
        assert text(first["hashed_password"]) == db_rows.HIDDEN

    def test_the_next_page_follows_the_key(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytest.importorskip("app.models.user")  # two seeded users to page
        monkeypatch.setattr(db_rows, "PAGE", 1)
        html = _tab(sqlite, "user")
        assert "after=" in (one(html, 'a[rel="next"]').get("href") or "")

    def test_a_row_opens_to_its_keys_and_each_opens_that_table(
        self, sqlite: TestClient
    ) -> None:
        """Under each row, the rows it points at and that point at it, each
        a link opening the other table's rows, filtered to them."""
        pytest.importorskip("app.models.user")
        user = db_rows.table_of("user")
        assert user is not None
        _, into = db_rows.keys(user)
        if not into:
            pytest.skip("nothing points at the user table in this stack")
        html = _tab(sqlite, "user")
        # across the whole row (a flex cell would sit in the first column)
        link = select(html, "#database-rows-body tr[data-links] > td[colspan] > div a")[
            0
        ]
        assert link.get("hx-target") == "#database-table"
        href = link.get("href") or ""
        assert f"table={into[0].table}" in href and "where=" in href
        followed = sqlite.get(href)
        assert followed.status_code == 200
        one(followed.text, "[data-rows]")

    def test_a_header_orders_the_table_or_sorts_the_page(
        self, sqlite: TestClient
    ) -> None:
        """A column an index serves orders the whole table (the server, by
        key, again for the other way); any other sorts the rows shown."""
        pytest.importorskip("app.models.user")
        user = db_rows.table_of("user")
        assert user is not None
        html = _tab(sqlite, "user")
        key = one(html, 'th[data-column="id"]')
        assert key.get("aria-sort") == "ascending"
        link = one(key, "a")
        assert link.get("hx-target") == "#database-rows"
        assert "order=id" in (link.get("href") or "")
        assert "dir=desc" in (link.get("href") or "")
        other = next(c for c in user.columns.keys() if c not in db_rows.sortable(user))
        one(html, f'th[data-column="{other}"] button[data-sort-rows]')

    def test_a_filter_is_a_column_picked_and_a_value(self, sqlite: TestClient) -> None:
        """A column the table has (never a secret), how it compares, a value,
        each filter a chip that takes it away; one the URL names that it
        does not have says so in place of the rows."""
        pytest.importorskip("app.models.user")
        user = db_rows.table_of("user")
        assert user is not None
        html = _tab(sqlite, "user")
        picks = [
            o.get("value")
            for o in select(
                html, 'form[data-rows-controls] select[name="column"] option'
            )
        ]
        assert picks == db_rows.filterable(user)
        controls = one(html, "form[data-rows-controls] [data-filter-allowed]")
        allowed = json.loads(controls.get("data-filter-allowed") or "")
        assert allowed["id"] == list(db_filters.OPERATORS)  # in the page, no request
        assert allowed["email"] == [":", "!="]
        ops = [o.get("value") for o in select(html, 'select[name="op"] option')]
        assert ops == [":", "!=", "<", "<=", ">", ">="]
        found = sqlite.get(f"{TABLES}?table=user&column=id&op=%3A&value=1").text
        at = list(user.columns.keys()).index("id")
        ids = {
            text(r.cssselect("td")[at])
            for r in select(found, "#database-rows-body tr.log-row")
        }
        assert ids == {"1"}
        chip = one(found, "[data-filter-chip]")
        assert "id" in text(chip) and "where" not in (chip.get("href") or "")
        later = sqlite.get(f"{TABLES}?table=user&column=id&op=%3E%3D&value=2").text
        assert "id ≥ 2" in text(one(later, "[data-filter-chip]"))
        comma = sqlite.get(f"{TABLES}?table=user&column=email&op=%3A&value=a,b").text
        one(comma, "[data-rows-bad]")
        none(comma, "[data-filter-chip]")  # the filter it could not carry, gone
        bad = sqlite.get(f"{TABLES}?table=user&where=nope:1")
        assert bad.status_code == 200
        assert "nope" in text(one(bad.text, "[data-rows-bad]"))
        one(bad.text, 'form[data-rows-controls] select[name="column"]')

    def test_every_link_keeps_the_rest_of_what_was_asked(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Clicking around a filtered, ordered table resets nothing: a chip
        keeps the order and the other filter, a header the filters, the next
        page all of it; a column no index serves says it reads the table."""
        pytest.importorskip("app.models.user")
        monkeypatch.setattr(db_rows, "PAGE", 1)
        html = _tab(sqlite, "user&order=email&dir=desc&where=id>=1,id<=99")
        chip = select(html, "[data-filter-chip]")[0].get("href") or ""
        assert "order=email" in chip and "dir=desc" in chip and "id%3C%3D99" in chip
        email = one(html, 'th[data-column="email"] a').get("href") or ""
        assert "where=" in email and "dir=" not in email  # the other way now
        assert "where=" in (one(html, 'th[data-column="id"] a').get("href") or "")
        later = one(html, 'a[rel="next"]').get("href") or ""
        assert all(part in later for part in ("where=", "order=email", "page=2"))
        labels = {
            o.get("value"): text(o)
            for o in select(html, 'select[name="column"] option')
        }
        assert labels["id"] == "id" and "(no index)" in labels["full_name"]

    def test_a_swap_of_the_rows_alone_leaves_out_the_picker(
        self, sqlite: TestClient
    ) -> None:
        """Paging, sorting and filtering swap the rows; the picker's every
        table would be rendered and thrown away."""
        name = db_rows.tables()[0]
        url = f"{TABLES}?table={name}"
        swap = sqlite.get(
            url, headers={"HX-Request": "true", "HX-Target": "database-rows"}
        )
        one(swap.text, "#database-rows [data-rows]")
        none(swap.text, "[data-tables-list] a")
        assert select(_tab(sqlite, name), "[data-tables-list] a")

    def test_a_read_past_its_time_says_so(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def slow(*_: object, **__: object) -> None:
            raise db_rows.ReadTooSlowError("Stopped after 5 seconds.")

        monkeypatch.setattr(db_rows, "page", slow)
        html = _tab(sqlite, db_rows.tables()[0])
        assert "Stopped" in text(one(html, "[data-rows-slow]"))

    def test_every_read_is_audited(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The rows are the app's data: who read which table, how it was
        asked, and how it went (ran, refused, stopped); a tab that reads
        none is not recorded."""

        def slow(*_: object, **__: object) -> None:
            raise db_rows.ReadTooSlowError("Stopped after 5 seconds.")

        name = db_rows.tables()[0]
        audit = recording(sqlite)
        _tab(sqlite, name)
        _tab(sqlite, name, "schema")
        assert sqlite.get(f"{TABLES}?table={name}&where=nope:1").status_code == 200
        monkeypatch.setattr(db_rows, "page", slow)
        _tab(sqlite, name)
        assert [(e["event_type"], e["outcome"], e["table"]) for e in audit.events] == [
            ("database.rows", "ran", name),
            ("database.rows", "refused", name),
            ("database.rows", "stopped", name),
        ]
        assert audit.events[1]["where"] == "nope:1"

    def test_a_table_it_cannot_read_says_why(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unread(*_: object, **__: object) -> None:
            raise db_rows.RowsUnreadError("no such table: member")

        monkeypatch.setattr(db_rows, "page", unread)
        audit = recording(sqlite)
        html = _tab(sqlite, db_rows.tables()[0])
        assert "no such table" in text(one(html, "[data-rows-bad]"))
        assert audit.events[0]["outcome"] == "failed"

    def test_the_rows_shown_download_or_copy(self, sqlite: TestClient) -> None:
        html = _tab(sqlite, db_rows.tables()[0])
        formats = select(html, '[data-export-rows="#database-rows-body"]')
        assert [(f.get("data-export-to"), f.get("data-export")) for f in formats] == [
            ("file", "csv"),
            ("file", "json"),
            ("copy", "tsv"),
            ("copy", "csv"),
            ("copy", "json"),
            ("copy", "markdown"),
        ]
        # Export buttons omit data-formula; rows.js reads it once from its script tag.
        assert all(f.get("data-formula") is None for f in formats)
        script = one(_get(sqlite), 'script[src*="js/rows.js"]')
        assert script.get("data-formula") == FORMULA.pattern

    def test_off_outside_dev_until_it_is_turned_on(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The rows are the app's data: outside dev, an admin turns them on;
        the table opens on its schema meanwhile."""
        monkeypatch.setattr(settings, "APP_ENV", "production")
        name = db_rows.tables()[0]
        none(_tab(sqlite, name), "[data-rows]")
        off = _tab(sqlite, name, "rows")
        none(off, "[data-rows]")
        assert exposure.ROWS in text(one(off, "[data-rows-off]"))
        monkeypatch.setattr(settings, exposure.ROWS, True)
        one(_tab(sqlite, name), "[data-rows]")


class TestQuery:
    """One read-only statement at a time, written in an editor that takes
    the top of the window (sql.js keeps its tabs), its answer in the same
    flat scroller as Rows under it, every run audited."""

    def _run(self, client: TestClient, sql: str) -> str:
        response = client.post(overseer_database_browser.QUERY_RUN, data={"sql": sql})
        assert response.status_code == 200
        return response.text

    def test_an_editor_over_the_scroller(self, sqlite: TestClient) -> None:
        html = _get(sqlite, "query")
        assert one(html, "[data-width]").get("data-width") == "workspace"
        one(html, "#database-query[data-sql-workbench] [data-sql-tabs]")
        form = one(html, "form[data-query][data-write]")
        assert form.get("hx-post") == overseer_database_browser.QUERY_RUN
        # Without the script, still a prompt: the box joins the form by ``form=``.
        one(html, f'textarea[name="sql"][form="{form.get("id")}"]')
        one(
            html,
            '[data-export-to="file"][data-export="csv"][data-export-rows="#database-query-body"]',
        )
        one(html, "#database-query-answer [data-scroll]")

    def test_a_table_opens_a_tab_reading_it(self, postgres: TestClient) -> None:
        """From Tables: a new tab with the table's rows, named as the
        dialect needs (``user`` is a word of PostgreSQL's)."""
        html = _get(postgres, "query?table=user")
        seed = one(html, "[data-sql-workbench]").get("data-seed")
        assert seed == 'SELECT * FROM "user"'
        assert one(_get(postgres, "query?table=nope"), "[data-sql-workbench]").get(
            "data-seed"
        ) in (None, "")

    def test_the_prompt_knows_the_dialect_and_each_tables_columns(
        self, postgres: TestClient
    ) -> None:
        """For the editor (sql.js): highlighting in the database's dialect,
        completing its tables and their columns."""
        editor = one(_get(postgres, "query"), "[data-sql-editor]")
        assert editor.get("data-dialect") == "postgresql"
        assert json.loads(editor.get("data-schema") or "") == {"user": ["id", "email"]}

    def test_its_rows_and_what_it_cost(self, sqlite: TestClient) -> None:
        audit = recording(sqlite)
        html = self._run(sqlite, "SELECT 1 AS one, 'two' AS two")
        assert table_text(html, "[data-rows]") == [{"one": "1", "two": "two"}]
        assert "read-only" in text(one(html, "[data-query-footer]"))
        assert len(select(html, "th button[data-sort-rows]")) == 2
        assert [(e["event_type"], e["outcome"]) for e in audit.events] == [
            ("database.query", "ran")
        ]
        assert audit.events[0]["detail"] == "SELECT 1 AS one, 'two' AS two"

    def test_a_capped_answer_says_so(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(db_query, "LIMIT", 1)
        html = self._run(sqlite, "SELECT 1 UNION ALL SELECT 2")
        assert "first 1" in text(one(html, "[data-query-footer]"))

    def test_a_statement_past_its_time_is_audited_as_stopped(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def slow(*_: object, **__: object) -> None:
            raise db_rows.ReadTooSlowError("Stopped after 5 seconds.")

        monkeypatch.setattr(db_query, "run", slow)
        audit = recording(sqlite)
        html = self._run(sqlite, "SELECT 1")
        assert "Stopped" in text(one(html, "[data-query-error]"))
        assert audit.events[0]["outcome"] == "stopped"

    def test_a_write_is_refused_and_audited(self, sqlite: TestClient) -> None:
        audit = recording(sqlite)
        html = self._run(sqlite, "DELETE FROM alembic_version")
        one(html, "[data-query-error]")
        none(html, "[data-rows]")
        assert audit.events[0]["outcome"] == "refused"

    def test_off_outside_dev_until_it_is_turned_on(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "APP_ENV", "production")
        off = _get(sqlite, "query")
        none(off, "form[data-query]")
        assert exposure.ROWS in text(one(off, "[data-rows-off]"))
        response = sqlite.post(
            overseer_database_browser.QUERY_RUN, data={"sql": "SELECT 1"}
        )
        assert response.status_code == 404
        saving = {"name": "orgs", "sql": "SELECT 1"}
        response = sqlite.post(overseer_database_saved.QUERY_SAVE, data=saving)
        assert response.status_code == 404
        assert sqlite.get(overseer_database_saved.QUERY_SAVE).status_code == 404

    @pytest.mark.queryspy(allow_n_plus_one=True)  # save, list, delete: each lists
    def test_a_tab_is_saved_for_every_admin_and_deleted(
        self, sqlite: TestClient
    ) -> None:
        """Kept in the app's database (DB-12) under its tab's name, audited;
        listed as the menu opens (a render reads no rows), each opening
        again as a tab (sql.js); deleting is audited too. A save or delete
        answers with a toast and tells the list to read again."""
        audit = recording(sqlite)
        page = _get(sqlite, "query")
        run = one(page, "form#database-run[data-query]")  # holds nothing
        assert run.get("hx-post") == overseer_database_browser.QUERY_RUN
        one(page, '[data-sql-editor] textarea[form="database-run"]')
        one(page, 'button[type="submit"][form="database-run"]')
        none(page, "form[data-query] [hx-get], form[data-query] [hx-post]")
        save = one(page, "#database-query [data-sql-save]")
        assert save.get("hx-post") == overseer_database_saved.QUERY_SAVE
        listed = one(page, "#database-saved")
        assert listed.get("hx-get") == overseer_database_saved.QUERY_SAVE
        assert "saved-queries from:body" in (listed.get("hx-trigger") or "")
        saving = {"name": "orgs", "sql": "SELECT * FROM org"}
        said = sqlite.post(overseer_database_saved.QUERY_SAVE, data=saving).headers
        assert (
            "Saved orgs" in said["HX-Trigger"] and "saved-queries" in said["HX-Trigger"]
        )
        listing = sqlite.get(overseer_database_saved.QUERY_SAVE).text
        kept = one(listing, '#database-saved [data-saved-open][data-name="orgs"]')
        assert kept.get("data-sql") == "SELECT * FROM org"
        forget = one(listing, "[data-saved-forget]").get("hx-post") or ""
        assert "Deleted orgs" in sqlite.post(forget).headers["HX-Trigger"]
        none(sqlite.get(overseer_database_saved.QUERY_SAVE).text, "[data-saved-open]")
        events = [(e["event_type"], e["outcome"], e["detail"]) for e in audit.events]
        assert events == [
            ("database.query_saved", "saved", "orgs"),
            ("database.query_forgotten", "forgotten", "orgs"),
        ]

    def test_a_tab_that_cannot_be_saved_says_why(self, sqlite: TestClient) -> None:
        audit = recording(sqlite)
        saving = {"name": " ", "sql": "SELECT 1"}
        response = sqlite.post(overseer_database_saved.QUERY_SAVE, data=saving)
        assert "name" in response.headers["HX-Trigger"]  # a warning toast
        assert audit.events[0]["outcome"] == "refused"


class TestMigrations:
    def test_marks_the_current_revision_and_shows_its_code(
        self, postgres: TestClient
    ) -> None:
        html = _get(postgres, "migrations")
        assert (
            text(one(html, "tbody tr:not([data-detail])").cssselect("td")[1])
            == "abcdef123456 (current)"
        )
        assert (
            "def upgrade():\n    pass"
            in one(html, "tr[data-detail] pre").text_content()
        )
        keywords = [text(k) for k in select(html, "tr[data-detail] .highlight span.k")]
        assert "def" in keywords


class TestSettings:
    def test_postgres_settings(self, postgres: TestClient) -> None:
        rows = {
            text(r.cssselect("td")[0]): text(r.cssselect("td")[1])
            for r in select(_get(postgres, "engine"), "tbody tr")
        }
        assert rows["max_connections"] == "100"
        assert rows["active_connections"] == "3"
        assert rows["wal_level"] == "replica"

    def test_sqlite_pragmas_read_as_words(self, sqlite: TestClient) -> None:
        rows = {
            text(r.cssselect("td")[0]): text(r.cssselect("td")[1])
            for r in select(_get(sqlite, "engine"), "tbody tr")
        }
        assert rows["journal_mode"] == "WAL"
        assert rows["synchronous"] == "NORMAL"
        assert rows["foreign_keys"] == "Enabled"
        assert rows["page_size"] == "4096 bytes"
        assert rows["db_efficiency"] == "97.50%"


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
    return _get(client, "activity" + (f"?{query}" if query else ""))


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
        frames = [
            f async for f in overseer_database.activity_events(query, max_frames=1)
        ]
        assert frames[0].startswith(f"event: {overseer_database.ACTIVITY_EVENT}")
        assert "jobs.py:40" in frames[0] and "chat.py:88" not in frames[0]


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
            _get(sqlite, "transactions"), "#database-transactions tbody tr"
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
        html = _get(postgres, "transactions")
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
        html = _get(postgres, "transactions")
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
        html = _get(sqlite, "transactions")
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
            one(_get(sqlite, "transactions"), "#database-transactions")
        )

    async def test_the_stream_sends_the_table(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _transactions(monkeypatch, [_row()], postgres=False)
        frames = [f async for f in overseer_database.events(max_frames=1)]
        assert frames[0].startswith(f"event: {overseer_database.EVENT}")
        assert "worker:268" in frames[0]

    def test_ending_a_connection_confirms_first(self, postgres: TestClient) -> None:
        dialog = postgres.get(overseer_database.END_CONFIRM.format(pid=41)).text
        form = one(dialog, "[hx-post]")
        assert form.get("hx-post") == overseer_database.END_API.format(pid=41)


class TestAudit:
    def test_the_audit_log_reads_newest_first_with_how_it_went(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.components.database import audit
        from app.components.database.models.audit import AuditEvent

        rows = [
            AuditEvent(
                id=2,
                at=datetime(2026, 11, 23, 9, 30),
                event_type="database.connection_end",
                actor_email="ops@example.com",
                target_type="connection",
                target_id="41",
                detail="Ended connection 41",
                context={"outcome": "ended"},
            ),
            AuditEvent(
                id=1,
                at=datetime(2026, 11, 23, 9, 0),
                event_type="auth.login",
                actor_id=7,
            ),
        ]

        monkeypatch.setattr(audit, "recent", AsyncMock(return_value=rows))
        html = _get(sqlite, "audit")
        shown = table_text(html, "#database-audit table")
        assert [(r["Event"], r["Actor"], r["Outcome"]) for r in shown] == [
            ("database.connection_end", "ops@example.com", "ended"),
            ("auth.login", "7", "-"),
        ]
        assert shown[0]["Target"] == "connection 41"
        assert shown[0]["Detail"] == "Ended connection 41"
        one(html, "#database-audit input[data-filter]")

    def test_nothing_audited_says_so(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.components.database import audit

        monkeypatch.setattr(audit, "recent", AsyncMock(return_value=[]))
        assert "Nothing audited yet" in text(
            one(_get(sqlite, "audit"), "#database-audit")
        )


@pytest.mark.parametrize("module", ["overseer_database", "ui_database"])
def test_the_page_imports_what_ships_with_a_database_where_it_uses_it(
    module: str,
) -> None:
    """The page and its helpers ship with every stack; what reads the
    database's own records ships only with a database, so they import it
    inside the functions that use it."""
    import ast
    import importlib
    import inspect

    database_only = {
        "app.components.database.audit",
        "app.core.db_activity",
        "app.services.system.db_transactions",
        "app.services.system.db_activity_search",
    }
    found = importlib.import_module(
        f"app.components.web_frontend.{module}"
        if module.startswith("overseer")
        else f"app.services.system.{module}"
    )
    imported = {
        name
        for node in ast.parse(inspect.getsource(found)).body
        if isinstance(node, ast.ImportFrom) and node.module
        for name in (node.module, *(f"{node.module}.{a.name}" for a in node.names))
    }
    assert not imported & database_only
