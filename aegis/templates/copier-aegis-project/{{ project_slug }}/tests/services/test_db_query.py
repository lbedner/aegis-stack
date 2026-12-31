"""One read-only statement as Overseer runs it (``db_query``): writes fail
by construction (a read-only connection), never by reading the SQL; one
statement at a time; rows capped; a secret never shown; stopped past its
time; and the connection handed back as writable as it came. What keeps a
secret on Postgres runs on one too, where ``TEST_POSTGRES_URL`` names it."""

from collections.abc import Iterator
from contextlib import nullcontext
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self, cast
from uuid import uuid4

import pytest
from sqlalchemy import Connection, Engine, create_engine, insert, make_url, select
from sqlalchemy.exc import DBAPIError

from app.core import exposure
from app.core.config import settings
from app.services.system import db_query, db_rows
from tests.services._db_fixtures import MEMBER, META, ORG, seed, seeded


@pytest.fixture
def engine(tmp_path: Path) -> Engine:
    return seeded(tmp_path)


def _run(sql: str, engine: Engine) -> db_query.Answer:
    return db_query.run(sql, metadata=META, engine=engine)


def test_a_select_answers_with_its_rows(engine: Engine) -> None:
    found = _run("SELECT id, name FROM org ORDER BY id;", engine)
    assert found.columns == ["id", "name"]
    assert found.rows == [["3", "Acme"], ["5", "Initech"]]
    assert not found.more


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO org (id, name) VALUES (9, 'x')",
        "UPDATE org SET name = 'x'",
        "DELETE FROM org",
        "DROP TABLE org",
        "CREATE TABLE t (id INTEGER)",
        "WITH n AS (SELECT 9 AS id) INSERT INTO org (id, name) SELECT id, 'x' FROM n",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA query_only = OFF",
        "PRAGMA writable_schema = ON",
    ],
)
def test_a_write_fails(sql: str, engine: Engine) -> None:
    with pytest.raises(db_query.QueryError):
        _run(sql, engine)
    with engine.connect() as conn:
        assert len(conn.execute(select(ORG)).all()) == 2


def test_one_statement_at_a_time(engine: Engine) -> None:
    with pytest.raises(db_query.QueryError):
        _run("SELECT 1; SELECT 2", engine)
    with pytest.raises(db_query.QueryError):
        _run("  ;  ", engine)


def test_rows_are_capped_and_say_so(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(db_query, "LIMIT", 10)
    found = _run("SELECT id FROM member", engine)
    assert len(found.rows) == 10 and found.more


def test_a_secret_stays_hidden(engine: Engine) -> None:
    """Shown as hidden under its own name (``SELECT *``)."""
    found = _run("SELECT * FROM member", engine)
    assert {"hashed_password", "api_token"} <= found.masked
    at = found.columns.index("hashed_password")
    assert {row[at] for row in found.rows} == {db_rows.HIDDEN}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT hashed_password AS h FROM member",
        "SELECT 1, 2, 3, 4, 5, 6, 7, 8, 9 UNION ALL SELECT * FROM member",
        "WITH t(a, b, c, d, e, f, g, h, i) AS (SELECT * FROM member) SELECT * FROM t",
        "SELECT upper(hashed_password) FROM member",
    ],
)
def test_a_secret_renamed_is_never_read(sql: str, engine: Engine) -> None:
    """However the statement reaches it, the database reads it as empty."""
    found = _run(sql, engine)
    assert not any("$2b$" in cell.lower() for row in found.rows for cell in row)


def plan(
    node: str, said: dict[str, Any] | None = None, *inside: dict[str, Any]
) -> dict[str, Any]:
    """One node of a plan as PostgreSQL's JSON gives it, over ``inside``."""
    return {"Node Type": node, **(said or {}), "Plans": list(inside)}


def explained(*node: Any) -> list[dict[str, Any]]:
    """``EXPLAIN``'s whole answer: the ``plan`` of ``node``."""
    return [{"Plan": plan(*node)}]


def test_postgres_refuses_a_plan_reading_a_table_with_a_secret() -> None:
    """Postgres cannot blank a column, so a statement whose plan reads such
    a table (``EXPLAIN``) is refused; its rows are on Rows, masked."""
    scan = plan("Seq Scan", {"Relation Name": "member", "Alias": "m"})
    read = explained("Append", {}, plan("Result"), scan)

    assert db_query.secret_read(read, {"member": frozenset({"pin"})}) == "member"
    assert db_query.secret_read(read, {"org": frozenset({"x"})}) is None


class _Postgres:
    """A Postgres connection's answers, in order (``is_superuser``, the
    plan, then the statement's: no rows), what it was sent, and whether it
    was thrown away."""

    dialect = SimpleNamespace(
        name="postgresql",
        identifier_preparer=SimpleNamespace(quote=lambda name: f'"{name}"'),
    )

    def __init__(self, *answers: Any) -> None:
        self.answers = iter(answers)
        self.sent: list[str] = []
        self.invalidated = False

    def exec_driver_sql(self, sql: str) -> SimpleNamespace:
        self.sent.append(sql)
        answer = next(self.answers, None)
        return SimpleNamespace(scalar=lambda: answer, returns_rows=False)

    def execution_options(self, **_: Any) -> Self:
        return self

    def invalidate(self) -> None:
        self.invalidated = True


def test_postgres_refuses_what_its_plan_cannot_show() -> None:
    """SQL run inside a function (``query_to_xml``), the planner's samples
    of every column (``pg_stats``), another connection ended: the plan
    names each (``EXPLAIN VERBOSE``, as PostgreSQL 16 writes it), never
    what it reads or does."""
    xml = explained(
        "Result",
        {
            "Output": [
                "query_to_xml('select token from refresh_token'::text, true, "
                "false, ''::text)"
            ]
        },
    )
    sampled = plan("Seq Scan", {"Relation Name": "pg_statistic"})
    stats = explained("Subquery Scan", {}, sampled)
    kill = explained("Result", {"One-Time Filter": "pg_terminate_backend(1, '0')"})
    org = {"Relation Name": "org", "Output": ["id", "lower(name)"]}
    plain = explained("Seq Scan", org)
    found = [db_query.unseen(p) for p in (xml, stats, kill, plain)]
    assert found == ["query_to_xml", "pg_statistic", "pg_terminate_backend", None]
    conn = _Postgres("off", xml)
    with pytest.raises(db_query.QueryError, match="query_to_xml"):
        db_query._vet(cast(Connection, conn), "SELECT 1", {}, reader=None)
    assert conn.sent[-1].startswith("EXPLAIN (VERBOSE, FORMAT JSON)")


def test_postgres_refuses_a_superuser_outside_dev(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A read-only transaction does not stop a superuser's ``COPY ... TO
    PROGRAM``: outside dev, nothing is planned; in dev, it runs."""
    monkeypatch.setattr(settings, "APP_ENV", "production")
    conn = _Postgres("on")
    with pytest.raises(db_query.QueryError, match="superuser"):
        db_query._vet(cast(Connection, conn), "SELECT 1", {}, reader=None)
    assert len(conn.sent) == 1
    monkeypatch.setattr(settings, "APP_ENV", "dev")
    db_query._vet(
        cast(Connection, _Postgres("on", explained("Result"))),
        "SELECT 1",
        {},
        reader=None,
    )


def test_postgres_throws_the_connection_away_after_each_statement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whatever a statement set (``SET``, a temp table) leaves with it,
    failed or not."""
    conn = _Postgres("off", explained("Result"))
    monkeypatch.setattr(db_rows, "reading", lambda *_: nullcontext(conn))
    with pytest.raises(db_query.QueryError, match="no rows"):
        db_query.run("SET work_mem = '1GB'", metadata=META)
    assert conn.invalidated and conn.sent[-1] == "SET work_mem = '1GB'"


def test_cells_are_redacted_and_cut(engine: Engine) -> None:
    bio, avatar = _run("SELECT bio, avatar FROM member WHERE id = 1", engine).rows[0]
    assert "s3cret" not in bio and len(bio) <= db_rows.CELL + 1
    assert avatar == "binary, 16 bytes"


def test_a_query_past_its_time_is_stopped(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """... and its connection still goes back writable: the pool hands the
    same one to the app's next write."""
    monkeypatch.setattr(db_rows, "SECONDS", -1.0)
    monkeypatch.setattr(db_rows, "STEPS", 1)
    with pytest.raises(db_rows.ReadTooSlowError):
        _run(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
            "SELECT count(*) FROM n",
            engine,
        )
    with engine.begin() as conn:
        conn.execute(insert(ORG), {"id": 9, "name": "Later"})


def test_hidden_where_rows_are_not_shown(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(exposure, "refusal", lambda flag: "off here.")
    with pytest.raises(db_rows.RowsHiddenError):
        _run("SELECT 1", engine)


def test_secrets_are_read_from_every_table() -> None:
    found = db_rows.secrets(META)
    assert found == {"member": frozenset({"hashed_password", "api_token"})}


def test_postgres_grants_a_reader_every_table_but_its_secrets() -> None:
    """Each model table is granted the columns the models know, a secret's
    left out (a column privilege), so a column a later migration adds stays
    unread until the grants are made again; one process at a time."""
    found = db_query.grants(
        "app_overseer_reader",
        [MEMBER, ORG],
        {"member": frozenset({"hashed_password", "api_token"})},
        "public",
        lambda name: f'"{name}"',
    )
    reader = '"app_overseer_reader"'
    assert f'GRANT SELECT ON ALL TABLES IN SCHEMA "public" TO {reader}' in found
    assert f'REVOKE SELECT ON "public"."member" FROM {reader}' in found
    granted = next(s for s in found if s.startswith('GRANT SELECT ("id"'))
    assert granted.endswith(f'ON "public"."member" TO {reader}')
    assert '"email"' in granted and '"hashed_password"' not in granted
    assert f'GRANT SELECT ("id", "name") ON "public"."org" TO {reader}' in found
    assert found[0].startswith("SELECT pg_advisory_xact_lock(")


def test_postgres_runs_a_statement_as_the_reader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Column privileges keep the secrets: a superuser login runs (setting
    the role drops its powers), and a table holding a secret is read but
    for it; reading the secret is PostgreSQL's own refusal, explained."""
    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setitem(settings.__dict__, exposure.ROWS, True)
    monkeypatch.setattr(db_query, "reader_role", lambda *_: "app_overseer_reader")
    read = explained("Seq Scan", {"Relation Name": "member"})
    conn = _Postgres(None, read)
    monkeypatch.setattr(db_rows, "reading", lambda *_: nullcontext(conn))
    with pytest.raises(db_query.QueryError, match="no rows"):
        db_query.run("SELECT id FROM member", metadata=META)
    assert conn.sent[0] == 'SET LOCAL ROLE "app_overseer_reader"'
    assert conn.sent[-1] == "SELECT id FROM member"

    class DeniedError(Exception):
        sqlstate = "42501"  # insufficient privilege

    def refuse(sql: str) -> SimpleNamespace:
        if sql.startswith("SELECT hashed"):
            raise DBAPIError(sql, {}, DeniedError("permission denied for table member"))
        return SimpleNamespace(scalar=lambda: read, returns_rows=False)

    conn = _Postgres()
    monkeypatch.setattr(conn, "exec_driver_sql", refuse)
    monkeypatch.setattr(db_rows, "reading", lambda *_: nullcontext(conn))
    with pytest.raises(db_query.QueryError, match="sees no column holding a secret"):
        db_query.run("SELECT hashed_password FROM member", metadata=META)


def test_a_reader_setup_that_failed_for_a_moment_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the login's refusal (it may not make roles) is kept; a dropped
    connection is asked again the next time."""

    class FlakyError(Exception):
        sqlstate = "08006"  # connection failure

    class DeniedError(Exception):
        sqlstate = "42501"  # insufficient privilege

    answers: list[Exception | str] = [FlakyError("lost"), "app_overseer_reader"]

    def make(*_: object) -> str:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise DBAPIError("", {}, answer)
        return answer

    monkeypatch.setattr(db_query, "_readers", {})
    monkeypatch.setattr(db_query, "_make_reader", make)
    flaky = cast(Engine, SimpleNamespace(dialect=_Postgres.dialect, url="pg://a"))
    assert db_query.reader_role(flaky, {}) is None
    assert db_query.reader_role(flaky, {}) == "app_overseer_reader"

    answers[:] = [DeniedError("permission denied to create role")]
    denied = cast(Engine, SimpleNamespace(dialect=_Postgres.dialect, url="pg://b"))
    assert db_query.reader_role(denied, {}) is None
    assert db_query.reader_role(denied, {}) is None  # kept: not asked again


@pytest.fixture
def postgres(monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    """The seeded tables on a real Postgres, in a schema of the test's own."""
    named = os.environ.get("TEST_POSTGRES_URL")
    if not named:
        pytest.skip("TEST_POSTGRES_URL names no Postgres to query")
    pytest.importorskip("psycopg2")
    url = make_url(named).set(drivername="postgresql")
    schema = f"query_{uuid4().hex[:12]}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema}"})
    monkeypatch.setattr(db_query, "_readers", {})
    try:
        seed(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
        admin.dispose()


@pytest.mark.parametrize("reader", [True, False], ids=["the reader role", "no role"])
def test_a_real_postgres_answers_but_for_its_secrets(
    postgres: Engine, monkeypatch: pytest.MonkeyPatch, reader: bool
) -> None:
    """The grants and the plans as PostgreSQL itself takes and writes them:
    a table with no secret is read, one is never read out of the other, and
    nothing is written, whether or not the login could make its reader."""
    if not reader:
        monkeypatch.setattr(db_query, "reader_role", lambda *_: None)
    orgs = "SELECT id, name FROM org ORDER BY id"
    assert _run(orgs, postgres).rows == [["3", "Acme"], ["5", "Initech"]]

    for sql, refused in (
        ("SELECT upper(h) FROM (SELECT hashed_password h FROM member) m", "secret"),
        ("SELECT m FROM member m", "secret"),
        ("SELECT most_common_vals FROM pg_stats", "pg_statistic"),
        ("SELECT query_to_xml('SELECT 1', true, false, '')", "query_to_xml"),
        ("DELETE FROM org", ""),
    ):
        with pytest.raises(db_query.QueryError, match=refused):
            _run(sql, postgres)
    assert len(_run(orgs, postgres).rows) == 2


def test_the_reader_reads_a_secrets_table_but_for_it(postgres: Engine) -> None:
    found = _run("SELECT id, email FROM member WHERE id = 1", postgres)

    assert found.rows == [["1", "m01@x.io"]]
