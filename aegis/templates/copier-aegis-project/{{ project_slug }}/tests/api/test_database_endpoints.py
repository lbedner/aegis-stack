"""Ending a Postgres connection from Overseer: an admin (anyone, without
auth) ends one of this database's connections, and every attempt is
audited. SQLite has nothing to end: its holder's container restarts."""

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
import pytest

from app.services.system import db_transactions
from tests._audit import ADMIN, Recorded, as_admin, as_stranger, recording

URL = "/api/v1/database/connections/{pid}/end"


@pytest.fixture
def audit(client: TestClient) -> Recorded:
    as_admin(client)
    return recording(client)


def _postgres(monkeypatch: pytest.MonkeyPatch, live: set[int]) -> list[int]:
    ended: list[int] = []

    async def end(pid: int) -> bool:
        ended.append(pid)
        return pid in live

    monkeypatch.setattr(db_transactions, "is_postgres", lambda: True)
    monkeypatch.setattr(db_transactions, "end", end)
    return ended


def test_an_admin_ends_a_connection_and_it_is_audited(
    client: TestClient, audit: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = _postgres(monkeypatch, {41})
    response = client.post(URL.format(pid=41))
    assert response.status_code == 200 and response.json() == {"ended": 41}
    assert ended == [41]
    (event,) = audit.events
    assert event["event_type"] == "database.connection_end"
    assert (event["actor_email"], event["pid"], event["outcome"]) == (
        ADMIN.email,
        41,
        "ended",
    )


def test_a_connection_that_is_not_this_databases_is_404_and_audited(
    client: TestClient, audit: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    _postgres(monkeypatch, set())
    assert client.post(URL.format(pid=99)).status_code == 404
    assert audit.events[0]["outcome"] == "refused"


def test_sqlite_has_no_connection_to_end(
    client: TestClient, audit: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db_transactions, "is_postgres", lambda: False)
    assert client.post(URL.format(pid=41)).status_code == 409
    assert audit.events[0]["outcome"] == "refused"


def test_the_audit_log_is_read_newest_first_by_kind_and_actor(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.components.database import audit as log
    from app.components.database.models.audit import AuditEvent

    recent = AsyncMock(
        return_value=[
            AuditEvent(id=1, event_type="auth.login", actor_email="a@example.com")
        ]
    )
    monkeypatch.setattr(log, "recent", recent)
    as_admin(client)
    response = client.get(
        "/api/v1/database/audit", params={"kind": "auth.", "actor": "a@example.com"}
    )
    assert response.status_code == 200
    [row] = response.json()
    assert (row["event_type"], row["actor_email"]) == ("auth.login", "a@example.com")
    recent.assert_awaited_once_with(200, kind="auth.", actor="a@example.com")


def test_anyone_else_neither_reads_who_did_what_nor_ends_anything(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended = _postgres(monkeypatch, {41})
    as_stranger(client)
    assert client.get("/api/v1/database/audit").status_code == 403
    assert client.post(URL.format(pid=41)).status_code == 403
    assert ended == []
