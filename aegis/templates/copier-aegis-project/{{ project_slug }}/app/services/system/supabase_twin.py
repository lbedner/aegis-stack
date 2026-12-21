"""An outside Supabase project read into the twin, nightly: the tables and
views of the schemas named, their foreign keys, and, where it keeps a
registry of its functions, each one and the apps that call it. Kept as
its last read (``ontology.outside``), laid over the app's own model.

Read only: every query goes through the project's
``execute_readonly_query`` RPC, which runs a SELECT and nothing else.
Nothing runs until a URL and key are set (Overseer > Secrets).
"""

import asyncio
import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.components.database import outside as kept_outside
from app.core import edges_http, secrets
from app.core.log import logger
from app.core.ontology import outside
from app.core.ontology.model import (
    AppNode,
    Edge,
    EdgeKind,
    FunctionNode,
    Kind,
    Node,
    ObjectField,
    TableNode,
    node_id,
)
from app.core.secrets import Secret

OWNER = "Outside system (Supabase)"
SECRETS = (
    Secret(
        "SUPABASE_URL",
        owner=OWNER,
        label="The project's URL: https://<ref>.supabase.co",
        secret=False,
    ),
    Secret(
        "SUPABASE_KEY",
        owner=OWNER,
        label="A key allowed to call execute_readonly_query (the service role's)",
    ),
    Secret(
        "SUPABASE_NAME",
        owner=OWNER,
        label="Its name in the twin: external:<name>",
        secret=False,
    ),
    Secret(
        "SUPABASE_SCHEMAS",
        owner=OWNER,
        label="The schemas read, comma-separated: public,llm",
        secret=False,
    ),
    Secret(
        "SUPABASE_REGISTRY",
        owner=OWNER,
        label="A table listing its functions (name, type, description, method, "
        "auth, schedule, is_active, project_refs), where it keeps one",
        secret=False,
    ),
)
JOB = "supabase_twin"  # its id in the schedule, and the twin's job node
RPC = "/rest/v1/rpc/execute_readonly_query"
TIMEOUT = httpx.Timeout(60.0)
NAME = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?$")
# An app's name names something: a letter or a digit in it.
NAMES_SOMETHING = re.compile(r"[A-Za-z0-9]").search

# One row per table or view: its columns in order, each primary key marked.
TABLES = """
select n.nspname as schema, c.relname as name, c.relkind as kind,
  coalesce(obj_description(c.oid, 'pg_class'), '') as description,
  coalesce((
    select json_agg(json_build_object(
      'name', a.attname,
      'type', format_type(a.atttypid, a.atttypmod),
      'nullable', not a.attnotnull,
      'primary_key', exists(
        select 1 from pg_index i
        where i.indrelid = c.oid and i.indisprimary and a.attnum = any(i.indkey)),
      'description', coalesce(col_description(c.oid, a.attnum), '')
    ) order by a.attnum)
    from pg_attribute a
    where a.attrelid = c.oid and a.attnum > 0 and not a.attisdropped
  ), '[]') as fields
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = any({schemas}) and c.relkind in ('r', 'p', 'v', 'm')
order by 1, 2
"""
# One row per foreign key, by its first column.
LINKS = """
select n.nspname as schema, c.relname as name, a.attname as via,
  fn.nspname as to_schema, f.relname as to_name, fa.attname as "to"
from pg_constraint k
join pg_class c on c.oid = k.conrelid
join pg_namespace n on n.oid = c.relnamespace
join pg_class f on f.oid = k.confrelid
join pg_namespace fn on fn.oid = f.relnamespace
join pg_attribute a on a.attrelid = k.conrelid and a.attnum = k.conkey[1]
join pg_attribute fa on fa.attrelid = k.confrelid and fa.attnum = k.confkey[1]
where k.contype = 'f' and n.nspname = any({schemas})
"""
FUNCTIONS = """
select name, type, coalesce(description, '') as description, method, auth,
  schedule, is_active, project_refs
from {registry} order by name
"""


def names_of(text: str) -> list[str]:
    """The schema or table names ``text`` lists, comma-separated; a name
    that is not a plain identifier is refused, as it goes into SQL."""
    names = [n.strip() for n in text.split(",") if n.strip()]
    if bad := [n for n in names if not NAME.match(n)]:
        raise ValueError(f"Not a schema or table name: {', '.join(bad)}")
    return names


def apps_of(kept: Any) -> list[str]:
    """The apps a registry row says call its function (``project_refs``):
    a list, or one kept as text (a JSON list, or one name); an entry that
    names nothing (a bracket, a blank) is left out."""
    if isinstance(kept, str):
        try:
            read = json.loads(kept)
        except ValueError:
            read = kept
        kept = read if isinstance(read, list) else [read]
    if not isinstance(kept, list):
        return []
    refs = [ref for ref in kept if isinstance(ref, str) and NAMES_SOMETHING(ref)]
    return list(dict.fromkeys(refs))  # named twice is one app


def snapshot_of(
    system: str,
    tables: list[dict[str, Any]],
    links: list[dict[str, Any]],
    functions: list[dict[str, Any]],
) -> tuple[list[Node], list[Edge]]:
    """The rows read as nodes and edges: the job reaching the system, a
    table per table or view, a link
    per foreign key between two of them (one leaving the schemas read has
    nothing to point at), a function per registry row and an app per
    project calling one."""
    nodes: list[Node] = [
        TableNode(
            name=f"{t['schema']}.{t['name']}",
            description=t["description"],
            view=t["kind"] in ("v", "m"),
            fields=tuple(ObjectField(**f) for f in t["fields"]),
        )
        for t in tables
    ]
    read = {n.id for n in nodes}
    reader = Edge(
        source=node_id(Kind.JOB, JOB), target=outside.owner(system), kind=EdgeKind.CALLS
    )
    edges = [reader] + [
        Edge(
            source=node_id(Kind.TABLE, f"{k['schema']}.{k['name']}"),
            target=target,
            kind=EdgeKind.LINK,
            via=k["via"],
            to=k["to"],
        )
        for k in links
        if (target := node_id(Kind.TABLE, f"{k['to_schema']}.{k['to_name']}")) in read
    ]
    apps: dict[str, AppNode] = {}
    for f in functions:
        nodes.append(
            FunctionNode(
                name=f["name"],
                type=f["type"],
                description=f["description"],
                method=f["method"],
                auth=f["auth"],
                schedule=f["schedule"],
                active=f["is_active"] is not False,
            )
        )
        for ref in apps_of(f["project_refs"]):
            app = apps.setdefault(ref, AppNode(name=ref))
            edges.append(
                Edge(
                    source=app.id,
                    target=node_id(Kind.FUNCTION, f["name"]),
                    kind=EdgeKind.CALLS,
                )
            )
    return [*nodes, *apps.values()], edges


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=TIMEOUT)


async def _rows(
    client: httpx.AsyncClient, url: str, key: str, sql: str
) -> list[dict[str, Any]]:
    """What ``sql`` (a SELECT) reads, through the read-only RPC. A legacy
    JWT key goes in both headers; a new ``sb_`` key only in ``apikey``."""
    headers = {"apikey": key}
    if not key.startswith("sb_"):
        headers["Authorization"] = f"Bearer {key}"
    found = await client.post(
        f"{url.rstrip('/')}{RPC}", json={"query_text": sql}, headers=headers
    )
    found.raise_for_status()
    rows: list[dict[str, Any]] = found.json()
    return rows


async def supabase_twin_job() -> None:
    """Read the project and keep it, in place of the last read; a failed
    read raises and leaves that one."""
    found = await secrets.get_many(*(s.name for s in SECRETS))
    url, key = found["SUPABASE_URL"], found["SUPABASE_KEY"]
    if not url or not key:
        logger.info("Supabase twin is not set up: no URL or key")
        return
    system = found["SUPABASE_NAME"] or "supabase"
    schemas = names_of(found["SUPABASE_SCHEMAS"] or "public")
    quoted = "array[" + ",".join(f"'{s}'" for s in schemas) + "]"
    registry = found["SUPABASE_REGISTRY"]
    # Its calls, as traffic sees them, are to this system (not ``Supabase``).
    edges_http.HOSTS[urlsplit(url).hostname or url] = outside.owner(system)
    async with _client() as client:
        tables, links, functions = await asyncio.gather(
            _rows(client, url, key, TABLES.format(schemas=quoted)),
            _rows(client, url, key, LINKS.format(schemas=quoted)),
            _rows(client, url, key, FUNCTIONS.format(registry=names_of(registry)[0]))
            if registry
            else asyncio.sleep(0, []),
        )
    nodes, edges = snapshot_of(system, tables, links, functions)
    await kept_outside.keep(system, nodes, edges)
    logger.info(
        "Supabase twin read",
        schemas=schemas,
        nodes=len(nodes),
        edges=len(edges),
    )
