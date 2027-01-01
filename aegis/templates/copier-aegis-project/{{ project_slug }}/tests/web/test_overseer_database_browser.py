"""Overseer > Database's Tables and Query: every table with its rows, schema
and relationships, and one read-only statement at a time, both audited and
both off outside dev until an admin turns them on."""

from datetime import UTC, datetime
import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import Table

from app.components.web_frontend import (
    overseer_container,
    overseer_database_browser,
    overseer_database_saved,
    overseer_zoom,
)
from app.core import exposure
from app.core.config import settings
from app.core.ontology import Kind, current
from app.core.ontology.model import ObjectNode
from app.core.untrusted import FORMULA
from app.services.system import (
    db_filters,
    db_query,
    db_rows,
    db_trend,
)
from app.services.system.service_pieces import Piece
from app.services.system.ui import registry_key
from tests._audit import recording
from tests._ontology import model_of
from tests.web import database_page
from tests.web.conftest import HX
from tests.web.database_page import POSTGRES, database_client, database_tab
from tests.web.dom import none, one, select, table_rows, table_text, text
from tests.web.overseer import page_html

postgres, sqlite = database_page.postgres, database_page.sqlite


TABLES = overseer_database_browser.TABLES_URL


QUERY = overseer_database_browser.QUERY_URL


@pytest.fixture
def user() -> Table:
    """The auth service's table, with the suite's seeded users in it."""
    pytest.importorskip("app.models.user")
    table = db_rows.table_of("user")
    assert table is not None
    return table


@pytest.fixture
def points_at_user(user: Table) -> Any:
    """A key of another table's that points at the user table."""
    _, into = db_rows.keys(user)
    if not into:
        pytest.skip("nothing points at the user table in this stack")
    return into[0]


def _slow(*_: object, **__: object) -> None:
    raise db_rows.ReadTooSlowError("Stopped after 5 seconds.")


def _tab(client: TestClient, table: str, tab: str = "") -> str:
    return page_html(
        client, TABLES, query=f"table={table}" + (f"&tab={tab}" if tab else "")
    )


class TestTables:
    """Everything about a table in one place, the whole width its own: the
    table's Rows, Schema and Relationships as tabs, and beside them the
    table picked, opening to the schema's tables to pick another."""

    def test_the_picker_opens_to_the_tables_under_their_schema(
        self, postgres: TestClient
    ) -> None:
        html = database_tab(postgres, "tables")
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

    @pytest.mark.usefixtures("user")
    def test_a_table_opens_on_its_tabs(self, postgres: TestClient) -> None:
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
        self, sqlite: TestClient, points_at_user: Any
    ) -> None:
        """The map's own nodes and lines (overseer_map, across): the tables
        pointing at it on the left, it in the middle, each a node with its
        keys on hover, leading to that table's relationships."""
        html = _tab(sqlite, "user", "relationships")
        one(html, "#database-table [data-map][data-across]")
        one(html, '[data-node="user"]')
        other = one(html, f'[data-node="{points_at_user.table}"]')
        assert f"{points_at_user.table}.{points_at_user.columns[0]}" in text(
            one(other, "[data-hint]")
        )
        title = one(other, "a[data-title]")
        assert (
            title.get("href")
            == f"{TABLES}?table={points_at_user.table}&tab=relationships"
        )
        assert title.get("hx-target") == "#database-table"  # as its tabs do
        one(
            html, f'path[data-link][data-from="{points_at_user.table}"][data-to="user"]'
        )
        # Each line says what its keys do, as the models declare them.
        said = [text(hint) for hint in select(html, "[data-line-hint]")]
        assert any(
            f"{points_at_user.table}.{points_at_user.columns[0]}" in s for s in said
        )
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
        client = database_client(
            app, monkeypatch, POSTGRES | {"table_schemas": [listed]}
        )
        picked = one(
            _tab(client, table, "schema"), f'[data-tables-list] a[href$="={table}"]'
        )
        assert text(one(picked, "[data-trend]")) == "+12 today"
        summary = text(one(_tab(client, table, "rows"), 'nav[aria-label="Pagination"]'))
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
        client = database_client(app, monkeypatch, metadata)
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

    @pytest.mark.usefixtures("user")
    def test_a_secret_never_reaches_the_page(self, sqlite: TestClient) -> None:
        first = table_rows(_tab(sqlite, "user"), "[data-rows]")[0]
        assert text(first["hashed_password"]) == db_rows.HIDDEN

    @pytest.mark.usefixtures("user")
    def test_the_next_page_follows_the_key(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(db_rows, "PAGE", 1)
        first = _tab(sqlite, "user")
        link = one(first, 'a[rel="next"]').get("href")
        assert "after=" in link

        then = sqlite.get(link).text

        shown = [
            text(table_rows(html, "[data-rows]")[0]["email"]) for html in (first, then)
        ]
        assert shown[0] != shown[1]

    def test_a_row_opens_to_its_keys_and_each_opens_that_table(
        self, sqlite: TestClient, points_at_user: Any
    ) -> None:
        """Under each row, the rows it points at and that point at it, each
        a link opening the other table's rows, filtered to them."""
        html = _tab(sqlite, "user")
        # across the whole row (a flex cell would sit in the first column)
        link = select(html, "#database-rows-body tr[data-links] > td[colspan] > div a")[
            0
        ]
        assert link.get("hx-target") == "#database-table"
        href = link.get("href") or ""
        assert f"table={points_at_user.table}" in href and "where=" in href
        followed = sqlite.get(href)
        assert followed.status_code == 200
        one(followed.text, "[data-rows]")

    def test_a_header_orders_the_table_or_sorts_the_page(
        self, sqlite: TestClient, user: Table
    ) -> None:
        """A column an index serves orders the whole table (the server, by
        key, again for the other way); any other sorts the rows shown."""
        html = _tab(sqlite, "user")
        key = one(html, 'th[data-column="id"]')
        assert key.get("aria-sort") == "ascending"
        link = one(key, "a")
        assert link.get("hx-target") == "#database-rows"
        assert "order=id" in (link.get("href") or "")
        assert "dir=desc" in (link.get("href") or "")
        other = next(c for c in user.columns.keys() if c not in db_rows.sortable(user))
        one(html, f'th[data-column="{other}"] button[data-sort-rows]')

    def test_a_filter_is_a_column_picked_and_a_value(
        self, sqlite: TestClient, user: Table
    ) -> None:
        """A column the table has (never a secret), how it compares, a value,
        each filter a chip that takes it away; one the URL names that it
        does not have says so in place of the rows."""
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

    @pytest.mark.usefixtures("user")
    def test_every_link_keeps_the_rest_of_what_was_asked(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Clicking around a filtered, ordered table resets nothing: a chip
        keeps the order and the other filter, a header the filters, the next
        page all of it; a column no index serves says it reads the table."""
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
        swap = sqlite.get(url, headers=HX | {"HX-Target": "database-rows"})
        one(swap.text, "#database-rows [data-rows]")
        none(swap.text, "[data-tables-list] a")
        assert select(_tab(sqlite, name), "[data-tables-list] a")

    def test_a_read_past_its_time_says_so(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(db_rows, "page", _slow)
        html = _tab(sqlite, db_rows.tables()[0])
        assert "Stopped" in text(one(html, "[data-rows-slow]"))

    def test_every_read_is_audited(
        self, sqlite: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The rows are the app's data: who read which table, how it was
        asked, and how it went (ran, refused, stopped); a tab that reads
        none is not recorded."""

        name = db_rows.tables()[0]
        audit = recording(sqlite)
        _tab(sqlite, name)
        _tab(sqlite, name, "schema")
        assert sqlite.get(f"{TABLES}?table={name}&where=nope:1").status_code == 200
        monkeypatch.setattr(db_rows, "page", _slow)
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
        script = one(database_tab(sqlite), 'script[src*="js/rows.js"]')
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
        html = database_tab(sqlite, "query")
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
        html = database_tab(postgres, "query?table=user")
        seed = one(html, "[data-sql-workbench]").get("data-seed")
        assert seed == 'SELECT * FROM "user"'
        assert one(
            database_tab(postgres, "query?table=nope"), "[data-sql-workbench]"
        ).get("data-seed") in (None, "")

    def test_the_prompt_knows_the_dialect_and_each_tables_columns(
        self, postgres: TestClient
    ) -> None:
        """For the editor (sql.js): highlighting in the database's dialect,
        completing its tables and their columns."""
        editor = one(database_tab(postgres, "query"), "[data-sql-editor]")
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
        monkeypatch.setattr(db_query, "run", _slow)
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
        off = database_tab(sqlite, "query")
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
        page = database_tab(sqlite, "query")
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
