"""The Overseer Database page: its sections, figures, migrations, engine
settings and audit log."""

from datetime import datetime
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from tests.web import database_page
from tests.web.database_page import database_tab
from tests.web.dom import figures, one, select, table_text, text

postgres, sqlite = database_page.postgres, database_page.sqlite


class TestSections:
    def test_its_sections_with_overview_first(self, postgres: TestClient) -> None:
        """The engine's own parameters (Engine), then the runtime sections, then
        the app settings its code reads (Settings)."""
        html = database_tab(postgres)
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
        shown = figures(database_tab(postgres), "#database-figures")
        assert shown["Total rows"] == "1,234"
        assert shown["Database size"] == "8 MB"
        assert shown["Connections"] == "3 / 100"

    def test_url_points_at_localhost_and_hides_the_password(
        self, postgres: TestClient
    ) -> None:
        url = text(one(database_tab(postgres), "#database-url code"))
        assert "@localhost:5432" in url
        assert "s3cret" not in url

    def test_sqlite_figures(self, sqlite: TestClient) -> None:
        shown = figures(database_tab(sqlite), "#database-figures")
        assert shown["Database size"] == "120 KB"
        assert shown["Connections"] == "1"


class TestMigrations:
    def test_marks_the_current_revision_and_shows_its_code(
        self, postgres: TestClient
    ) -> None:
        html = database_tab(postgres, "migrations")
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
            for r in select(database_tab(postgres, "engine"), "tbody tr")
        }
        assert rows["max_connections"] == "100"
        assert rows["active_connections"] == "3"
        assert rows["wal_level"] == "replica"

    def test_sqlite_pragmas_read_as_words(self, sqlite: TestClient) -> None:
        rows = {
            text(r.cssselect("td")[0]): text(r.cssselect("td")[1])
            for r in select(database_tab(sqlite, "engine"), "tbody tr")
        }
        assert rows["journal_mode"] == "WAL"
        assert rows["synchronous"] == "NORMAL"
        assert rows["foreign_keys"] == "Enabled"
        assert rows["page_size"] == "4096 bytes"
        assert rows["db_efficiency"] == "97.50%"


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
        html = database_tab(sqlite, "audit")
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
            one(database_tab(sqlite, "audit"), "#database-audit")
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
