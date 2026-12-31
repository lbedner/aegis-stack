"""An outside Supabase project read into the twin (``supabase_twin``): its
rows as nodes and edges, and the job that reads them only through the
project's read-only RPC."""

import json
from typing import Any

import httpx
import pytest

from app.core import edges_http
from app.core.ontology.model import (
    AppNode,
    EdgeKind,
    FunctionNode,
    ObjectField,
    TableNode,
)
from app.services.system import supabase_twin
from tests._secret_settings import secret_settings

TABLES = [
    {
        "schema": "public",
        "name": "users",
        "kind": "r",
        "description": "Members",
        "fields": [
            {
                "name": "id",
                "type": "uuid",
                "nullable": False,
                "primary_key": True,
                "description": "",
            },
        ],
    },
    {"schema": "llm", "name": "usage", "kind": "v", "description": "", "fields": []},
]
LINKS = [
    {
        "schema": "llm",
        "name": "usage",
        "via": "user_id",
        "to_schema": "public",
        "to_name": "users",
        "to": "id",
    },
    # Out of the schemas read: no table to point at.
    {
        "schema": "public",
        "name": "users",
        "via": "id",
        "to_schema": "auth",
        "to_name": "users",
        "to": "id",
    },
]
FUNCTIONS = [
    {
        "name": "send-sms",
        "type": "edge-function",
        "description": "Sends a text",
        "method": "POST",
        "auth": "service-role",
        "schedule": None,
        "is_active": True,
        "project_refs": ["coach", "launchpad"],
    },
    {
        "name": "nightly",
        "type": "cron",
        "description": "",
        "method": None,
        "auth": None,
        "schedule": "0 3 * * *",
        "is_active": False,
        "project_refs": None,
    },
]
SET_UP = {
    "SUPABASE_URL": "https://ref.supabase.co",
    "SUPABASE_KEY": "eyJ.test.key",
    "SUPABASE_NAME": "shop",
    "SUPABASE_SCHEMAS": "public, llm",
    "SUPABASE_REGISTRY": "supabase_manager",
}


def test_rows_become_tables_functions_apps_and_their_edges() -> None:
    nodes, edges = supabase_twin.snapshot_of("shop", TABLES, LINKS, FUNCTIONS)

    by_id = {n.id: n for n in nodes}
    assert by_id["table:public.users"] == TableNode(
        name="public.users",
        description="Members",
        fields=(ObjectField(name="id", type="uuid", primary_key=True),),
    )
    assert by_id["table:llm.usage"] == TableNode(name="llm.usage", view=True)
    assert by_id["function:send-sms"] == FunctionNode(
        name="send-sms",
        type="edge-function",
        description="Sends a text",
        method="POST",
        auth="service-role",
    )
    assert by_id["function:nightly"].active is False  # type: ignore[union-attr]
    assert by_id["app:coach"] == AppNode(name="coach")
    found = {(e.source, e.target, e.kind, e.via, e.to) for e in edges}
    assert found == {
        # The job that reads it, so the app's own half reaches this one.
        ("job:supabase_twin", "external:shop", EdgeKind.CALLS, None, None),
        ("table:llm.usage", "table:public.users", EdgeKind.LINK, "user_id", "id"),
        ("app:coach", "function:send-sms", EdgeKind.CALLS, None, None),
        ("app:launchpad", "function:send-sms", EdgeKind.CALLS, None, None),
    }


@pytest.mark.parametrize(
    ("kept", "apps"),
    [
        (["coach", "launchpad"], ["coach", "launchpad"]),
        # Named twice, it calls the function once: the count by app said two.
        (["coach", "coach"], ["coach"]),
        (None, []),
        # A registry keeps some rows' list as text: read letter by letter,
        # "[]" was two apps named "[" and "]", each calling the function.
        ("[]", []),
        ('["coach"]', ["coach"]),
        ("coach", ["coach"]),
        (["[", "coach", " ", "]"], ["coach"]),
        # Text that is JSON, but no list: its one name, or nothing.
        ('"coach"', ["coach"]),
        ("null", []),
        ("123", []),
        (5, []),
    ],
)
def test_the_apps_a_row_names_are_read_however_it_keeps_them(
    kept: Any, apps: list[str]
) -> None:
    assert supabase_twin.apps_of(kept) == apps


def test_a_schema_name_that_is_not_one_is_refused() -> None:
    with pytest.raises(ValueError, match="public; drop"):
        supabase_twin.names_of("public; drop")


class Project:
    """The outside project: what it answers each read with, what it was
    asked, and the snapshots kept of it."""

    def __init__(self) -> None:
        self.answers = {
            "tables": httpx.Response(200, json=TABLES),
            "links": httpx.Response(200, json=LINKS),
            "functions": httpx.Response(200, json=FUNCTIONS),
        }
        self.asked: list[httpx.Request] = []
        self.kept: list[tuple[str, list[Any], list[Any]]] = []

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        sql = json.loads(request.content)["query_text"]
        if "supabase_manager" in sql:
            return self.answers["functions"]
        return self.answers["links" if "pg_constraint" in sql else "tables"]

    async def keep(self, system: str, nodes: Any, edges: Any) -> None:
        self.kept.append((system, list(nodes), list(edges)))

    async def read(self) -> None:
        """The nightly job, set up to read it."""
        with secret_settings(*SET_UP) as s:
            for name, value in SET_UP.items():
                setattr(s, name, value)
            await supabase_twin.supabase_twin_job()


@pytest.fixture
def project(monkeypatch: pytest.MonkeyPatch) -> Project:
    found = Project()
    transport = httpx.MockTransport(found.answer)
    monkeypatch.setattr(
        supabase_twin, "_client", lambda: httpx.AsyncClient(transport=transport)
    )
    monkeypatch.setattr(supabase_twin.kept_outside, "keep", found.keep)
    monkeypatch.setattr(edges_http, "HOSTS", dict(edges_http.HOSTS))
    return found


async def test_unset_it_reads_nothing(project: Project) -> None:
    with secret_settings(*SET_UP):
        await supabase_twin.supabase_twin_job()

    assert (project.asked, project.kept) == ([], [])


async def test_the_job_reads_through_the_read_only_rpc_and_keeps_the_snapshot(
    project: Project,
) -> None:
    await project.read()

    asked = project.asked
    queries = [json.loads(r.content)["query_text"] for r in asked]
    assert {r.url.path for r in asked} == {"/rest/v1/rpc/execute_readonly_query"}
    assert all(r.headers["apikey"] == "eyJ.test.key" for r in asked)
    assert all(sql.lstrip().lower().startswith("select") for sql in queries)
    assert any("array['public','llm']" in sql for sql in queries)
    [(system, nodes, edges)] = project.kept
    assert system == "shop"
    assert "table:public.users" in {n.id for n in nodes}
    assert len(edges) == 4
    # Its call, as traffic sees it, is to the system it read, not to a
    # second ``external:Supabase`` with none of its tables.
    assert edges_http.target("ref.supabase.co") == ("external:shop", False)


@pytest.mark.parametrize("read", ["tables", "links", "functions"])
async def test_a_read_that_fails_raises_and_leaves_the_last_snapshot(
    project: Project, read: str
) -> None:
    """Its body can still read as rows: none, here."""
    project.answers[read] = httpx.Response(500, json=[])

    with pytest.raises(httpx.HTTPStatusError):
        await project.read()

    assert project.kept == []
