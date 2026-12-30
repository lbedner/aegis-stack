"""An outside assistant (Claude Desktop, Claude Code, a local model) reads
the app through the same registered tools its own agents use."""

import json
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

from fastmcp import Client
from mcp.types import Implementation
from pydantic import BaseModel
import pytest

from app.components.mcp.health import check_mcp_health
from app.components.mcp.server import build_server, served_effects
from app.core.config import settings
from app.core.figures import FIGURES
from app.core.tools import load_tools, register_tool
from app.services.system import ui_mcp
from app.services.system.models import ComponentStatusType
from tests.components.mcp_calls import Recorder

PROJECT = Path(__file__).resolve().parents[2]


async def lookup(order_id: str) -> dict[str, Any]:
    """Look up an order by id."""
    return {"order_id": order_id, "total_cents": 1250}


class Spend(BaseModel):
    model_config = FIGURES

    net_cents: int


async def spend() -> Spend:
    """What was spent."""
    return Spend(net_cents=-149_203)


async def broken() -> str:
    """Always refuses."""
    raise ValueError("no such order")


async def save(note: str) -> str:
    """Save a note."""
    return note


@pytest.fixture
def loaded() -> None:
    """Every app tool registered before a test snapshots the registry, so
    its cleanup never unregisters a module's tools (``clean_registry``)."""
    load_tools()


@pytest.fixture
def tools(loaded: None, clean_registry: None) -> None:
    register_tool("lookup", lookup, effect="read")
    register_tool("spend", spend, effect="read")
    register_tool("broken", broken, effect="read")
    register_tool("save", save, effect="writes")


@pytest.mark.usefixtures("tools")
async def test_a_client_sees_exactly_the_granted_servable_tools() -> None:
    """A write never reaches an outside assistant, whatever the grant says,
    and an ungranted read does not exist to it."""
    server = build_server(["save", "lookup", "never-registered"])

    async with Client(server) as client:
        names = [tool.name for tool in await client.list_tools()]

    assert names == ["lookup"]


@pytest.mark.usefixtures("tools")
async def test_a_call_returns_what_the_tool_returns() -> None:
    """Same computation as a chat agent's call: the registered callable,
    its money in dollars beside the cents as an agent reads it."""
    server = build_server(["lookup"])

    async with Client(server) as client:
        result = await client.call_tool("lookup", {"order_id": "A1"})

    assert result.data == {**await lookup("A1"), "total_usd": "$12.50"}


@pytest.mark.usefixtures("tools")
async def test_a_typed_answer_carries_its_dollars_past_its_schema() -> None:
    """A model's schema forbids keys it does not name; the served schema
    names each ``*_usd`` beside its cents, so the dollars are not refused."""
    server = build_server(["spend"])

    async with Client(server) as client:
        result = await client.call_tool("spend", {})

    assert result.structured_content == {
        "net_cents": -149_203,
        "net_usd": "-$1,492.03",
    }


@pytest.mark.usefixtures("tools")
async def test_every_call_is_recorded_with_what_debugging_needs() -> None:
    """Enough to tell what a client asked, what it got and why it failed:
    the arguments it sent, the response, its version and session, and the
    error it got back."""
    calls = Recorder()
    server = build_server(["lookup", "broken"], record=calls)
    claude = Implementation(name="claude-code", version="1.0")

    async with Client(server, client_info=claude) as client:
        await client.call_tool("lookup", {"order_id": "A1"})
        await client.call_tool("broken", {}, raise_on_error=False)

    looked, broke = calls
    assert [(c.tool, c.client, c.ok) for c in calls] == [
        ("lookup", "claude-code", True),
        ("broken", "claude-code", False),
    ]
    assert looked.result_bytes > 0
    assert looked.args == '{"order_id": "A1"}'
    assert looked.client_version == "1.0"
    assert looked.session and looked.session == broke.session
    assert looked.error is None
    assert json.loads(looked.response or "") == {
        **await lookup("A1"),
        "total_usd": "$12.50",
    }
    assert broke.response is None
    assert broke.error and "no such order" in broke.error


def test_the_default_grant_names_only_servable_tools() -> None:
    """``served_effects`` drops an unknown name without a word, so a renamed
    or removed tool must fail here instead of vanishing from every client."""
    load_tools()

    assert list(served_effects(settings.MCP_TOOLS)) == settings.MCP_TOOLS


@pytest.mark.usefixtures("tools")
def test_the_grant_view_says_what_is_served_and_why_the_rest_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the Overseer shows: served tools with their effect, and each
    granted name a client will never see, with the reason."""
    monkeypatch.setattr(settings, "MCP_TOOLS", ["lookup", "save", "gone"])

    view = ui_mcp.grant()

    assert [(t["name"], t["effect"]) for t in view["served"]] == [("lookup", "read")]
    assert {t["name"]: t["reason"] for t in view["dropped"]} == {
        "save": "Writes are never served",
        "gone": "No tool by that name",
    }


async def wrapped() -> str:
    """Look up an order by id, with its lines,
    its payments and its refunds. Slow on a cold cache."""
    return ""


@pytest.mark.usefixtures("tools")
def test_a_tool_is_described_by_its_whole_first_sentence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A docstring wraps mid-sentence; the Overseer shows the sentence, not
    the first line it happens to wrap at."""
    register_tool("wrapped", wrapped, effect="read")
    monkeypatch.setattr(settings, "MCP_TOOLS", ["wrapped"])

    [served] = ui_mcp.grant()["served"]

    assert served["about"] == (
        "Look up an order by id, with its lines, its payments and its refunds"
    )


@pytest.mark.usefixtures("tools")
@pytest.mark.parametrize(
    ("granted", "tokens", "status", "served", "transport"),
    [
        (["lookup", "save"], False, ComponentStatusType.HEALTHY, (1, 1), "stdio"),
        (["lookup"], True, ComponentStatusType.HEALTHY, (1, 0), "stdio, http"),
        ([], False, ComponentStatusType.WARNING, (0, 0), "stdio"),
    ],
    ids=["one of two servable", "with a token", "nothing served"],
)
async def test_health_says_what_is_served_and_how(
    monkeypatch: pytest.MonkeyPatch,
    granted: list[str],
    tokens: bool,
    status: ComponentStatusType,
    served: tuple[int, int],
    transport: str,
) -> None:
    monkeypatch.setattr(settings, "MCP_TOOLS", granted)
    monkeypatch.setattr(ui_mcp, "has_tokens", lambda: tokens)

    found = await check_mcp_health()

    said = found.metadata
    assert (found.status, said["transport"]) == (status, transport)
    assert (said["served"], said["dropped"]) == served
    # Nothing served: it names the setting to change.
    assert ("MCP_TOOLS" in found.message) is (not granted)


def test_stdout_carries_only_the_protocol() -> None:
    """The CLI speaks MCP over stdio: one stray log line on stdout and a
    client reads garbage, so every line it writes must be JSON-RPC."""
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ]
    server = subprocess.Popen(
        [sys.executable, "-m", "app.cli.main", "mcp"],
        cwd=PROJECT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env={**os.environ, "MCP_TOOLS": "[]"},
    )
    assert server.stdin is not None and server.stdout is not None
    watchdog = threading.Timer(60, server.kill)
    watchdog.start()
    messages: list[dict[str, Any]] = []
    try:
        for request in requests:
            server.stdin.write(json.dumps(request) + "\n")
            server.stdin.flush()
        # Read until the listing answers; a log line here fails to parse.
        while not any(m.get("id") == 2 for m in messages):
            line = server.stdout.readline()
            if not line:
                break
            if line.strip():
                messages.append(json.loads(line))
    finally:
        watchdog.cancel()
        server.kill()
        server.wait()

    listed = next(m for m in messages if m.get("id") == 2)
    assert listed["result"]["tools"] == []
