"""The Overseer AI page's Agents and Memory sections: the agent registry
(each agent's definition, edited in the drawer), context modules (edited,
with a preview of what they render), and the facts saved about a user
(corrected and forgotten). Every write goes through the registry's own
functions on the request's session, and what is saved is read back."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

pytest.importorskip(
    "app.services.ai.domains.chat.agent_registry",
    reason="agents and memory need an AI persistence backend",
)

from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from app.components.web_frontend import chat_models, overseer_ai_agents  # noqa: E402
from app.models.conversation import Conversation  # noqa: E402
from app.services.ai.domains.chat.agent_registry import list_agents  # noqa: E402
from app.services.ai.domains.chat.context_modules import (  # noqa: E402
    list_context_modules,
)
from app.services.ai.domains.chat.user_memory import (  # noqa: E402
    DEFAULT_MEMORY_USER_ID,
    list_user_facts,
    save_user_fact,
)
from app.services.ai.models.agents import (  # noqa: E402
    Agent,
    AgentTool,
    ContextModule,
    Tool,
)
from tests.services.ai._agents import add_agent  # noqa: E402
from tests.services.ai._catalog import listed  # noqa: E402
from tests.web.dom import one, select, text, triggers  # noqa: E402
from tests.web.overseer import (  # noqa: E402
    AI,
    on_session,
    page_html,
    sign_in,
    status_with,
)

PAGE = "/overseer/services/ai"
PARTIALS = "/partials/overseer/ai"
HAIKU = "claude-haiku-4-5-20251001"
# What this install can call (the catalog reads on a connection of its own).
CATALOG = [
    {"model_id": HAIKU, "title": "Anthropic: Claude Haiku 4.5", "vendor": "Anthropic"},
    {"model_id": "qwen3:4b", "title": "qwen3:4b", "vendor": "Ollama"},
]


@pytest.fixture
def client(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession
) -> TestClient:
    async def catalog(mode: str = "chat") -> list[dict[str, Any]]:
        return CATALOG

    monkeypatch.setattr(chat_models, "catalog", catalog)
    on_session(app, async_db_session)
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


@pytest.fixture
async def illiana(async_db_session: AsyncSession) -> Agent:
    """Illiana, granted two of the three tools and one of the two modules;
    and Helper, off, on the active model."""
    tools = [Tool(name=n) for n in ("ledger", "save_memory", "search_transactions")]
    async_db_session.add_all(tools)
    async_db_session.add(
        ContextModule(
            slug="app_map",
            name="App map",
            category="system",
            prompt_content="The app has a ledger.",
            context_key="app_map",
            is_active=False,
        )
    )
    model = await listed(async_db_session, HAIKU, served_by="anthropic")
    her = await add_agent(
        async_db_session,
        "illiana",
        description="The finance analyst",
        category="finance",
        llm_id=model.id,
        temperature=0.3,
        max_tokens=2000,
        system_prompt="You are careful with money.",
        extends="assistant",
        context_modules=["recent_chats"],
    )
    await add_agent(async_db_session, "helper", is_active=False)
    async_db_session.add_all(
        AgentTool(agent_id=her.id, tool_id=t.id) for t in tools[1:]
    )
    await async_db_session.commit()
    return her


@pytest.fixture
async def memory(illiana: Agent, async_db_session: AsyncSession) -> None:
    """A module a fetcher renders, and two facts saved."""
    async_db_session.add(
        ContextModule(
            slug="recent_chats",
            name="Recent chats",
            category="memory",
            fetch_function="recent_conversations",
            context_key="recent",
            priority=10,
            token_estimate=200,
        )
    )
    for fact, category in (
        ("Rent is $2,100", "finance"),
        ("Prefers short answers", "general"),
    ):
        await save_user_fact(
            DEFAULT_MEMORY_USER_ID, fact, category, session=async_db_session
        )
    await async_db_session.commit()


async def _agent(session: AsyncSession, slug: str = "illiana") -> Agent:
    return next(a for a in await list_agents(session=session) if a.slug == slug)


async def _module(session: AsyncSession, slug: str) -> ContextModule:
    modules = await list_context_modules(session, active_only=False)
    return next(m for m in modules if m.slug == slug)


async def _facts(session: AsyncSession) -> list[tuple[str, str]]:
    kept = await list_user_facts(DEFAULT_MEMORY_USER_ID, session=session)
    return [(f.fact, f.category) for f in kept]


def _get(client: TestClient, section: str, query: str = "") -> str:
    return page_html(client, PAGE, section, query)


def _row(html: str, table: str, name: str) -> str:
    [row] = [r for r in select(html, f"{table} tbody tr") if name in text(r)]
    return text(row)


@pytest.mark.usefixtures("illiana")
def test_agents_list_each_definition(client: TestClient) -> None:
    html = _get(client, "agents")
    hers = _row(html, "#ai-agents", "Illiana")
    assert "finance" in hers and HAIKU in hers and "Active" in hers
    other = _row(html, "#ai-agents", "Helper")
    assert "Default" in other and "Off" in other


@pytest.mark.usefixtures("illiana")
@pytest.mark.queryspy(allow_n_plus_one=True)  # two pages in turn
def test_an_agent_opens_in_the_drawer(client: TestClient) -> None:
    links = [a.get("href") for a in select(_get(client, "agents"), "#ai-agents a")]
    assert any("agent=illiana" in link for link in links)
    sync = one(_get(client, "agents", "agent=illiana"), "[data-drawer-sync]")
    assert sync.get("data-drawer-url") == f"{PARTIALS}/agents/illiana/drawer"


@pytest.mark.usefixtures("memory")
def test_the_drawer_edits_the_definition(client: TestClient) -> None:
    html = client.get(f"{PARTIALS}/agents/illiana/drawer").text
    form = one(html, "form[data-agent]")
    # Her grants are ticks in the form: what she has, ticked, beside
    # what she could have. Kept per agent, never across agents.
    ticked = {
        (box.get("name"), box.get("value"))
        for box in select(form, "input[type=checkbox][checked]")
        if box.get("name") in ("tools", "context_modules")
    }
    assert ticked == {
        ("tools", "save_memory"),
        ("tools", "search_transactions"),
        ("context_modules", "recent_chats"),
    }
    assert one(form, "input[name=tools][value=ledger]").get("checked") is None
    kept = {box.get("id") for box in select(form, "[hx-preserve]")}
    assert kept == {"agent-tools-illiana", "agent-modules-illiana"}
    assert one(form, "input[name=name]").get("value") == "Illiana"
    assert "careful with money" in text(one(form, "textarea[name=system_prompt]"))
    assert one(form, "input[name=is_active]").get("checked") is not None
    assert one(form, "input[name=code_mode]").get("checked") is None
    for name, level in (("answer_length", "normal"), ("call_length", "brief")):
        chosen = one(form, f"select[name={name}] option[selected]")
        assert chosen.get("value") == level
    grants = text(one(html, "#ai-agent-grants"))
    assert "Extends" in grants and "assistant" in grants
    # What it leaves unticked is its parent's: said beside the ticks.
    assert "assistant" in text(one(form, "[data-inherits]"))
    assert "takes that section's place" in text(one(form, "[data-extends-prompt]"))


@pytest.mark.usefixtures("memory")
@pytest.mark.parametrize("path", ["agents/nobody", "modules/nobody"])
def test_a_drawer_on_nothing_is_not_found(client: TestClient, path: str) -> None:
    assert client.get(f"{PARTIALS}/{path}/drawer").status_code == 404


@pytest.mark.parametrize("model_id", [HAIKU, "retired-model-1", None])
async def test_the_model_is_picked_from_the_models_this_install_can_call(
    client: TestClient, async_db_session: AsyncSession, model_id: str | None
) -> None:
    """Grouped by vendor, blank for the active model; a model the catalog no
    longer lists stays chosen, so saving does not quietly drop it."""
    llm = await listed(async_db_session, model_id) if model_id else None
    await add_agent(async_db_session, "illiana", llm_id=llm.id if llm else None)

    form = one(client.get(f"{PARTIALS}/agents/illiana/drawer").text, "form[data-agent]")

    picker = one(form, "select[name=model_id]")
    assert text(select(picker, "option")[0]) == "The active model"
    groups = [g.get("label") for g in select(picker, "optgroup")]
    assert {"Anthropic", "Ollama"} <= set(groups)
    chosen = one(picker, "option[selected]")
    assert chosen.get("value") == (model_id or "")
    if model_id == "retired-model-1":
        assert model_id in text(chosen)


async def test_the_model_list_is_read_after_the_agent_is(
    async_db_session: AsyncSession, illiana: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The catalog reads on its own connection: with the agent's read still
    open on the request's, SQLite makes it wait out the busy timeout behind
    its own request, and the drawer hangs, then comes up empty."""
    open_at_catalog: list[bool] = []

    async def catalog(mode: str = "chat") -> list[dict[str, Any]]:
        open_at_catalog.append(async_db_session.in_transaction())
        return CATALOG

    monkeypatch.setattr(chat_models, "catalog", catalog)
    assert await overseer_ai_agents.agent_context(async_db_session, "illiana")
    assert open_at_catalog == [False]


async def test_saving_an_agent_saves_what_the_form_says(
    client: TestClient, illiana: Agent, async_db_session: AsyncSession
) -> None:
    response = client.post(
        f"{PARTIALS}/agents/illiana",
        data={
            "name": "Illy",
            "description": "",
            "category": "finance",
            "model_id": "",
            "temperature": "0.5",
            "max_tokens": "",
            "system_prompt": "Be brief.",
            "code_mode": "on",
            "answer_length": "normal",
            "call_length": "detailed",
            "tools": ["ledger", "save_memory"],
        },
    )

    assert triggers(response)["toast"]["tone"] == "ok"
    saved = await _agent(async_db_session)
    assert (saved.name, saved.description, saved.category) == ("Illy", None, "finance")
    assert saved.system_prompt == "Be brief."
    assert saved.llm_id is None and saved.temperature == 0.5
    # A box cleared is the field's default; an unticked one is off.
    assert saved.max_tokens == Agent.model_fields["max_tokens"].default
    assert (saved.is_active, saved.code_mode) == (False, True)
    assert (saved.answer_length, saved.call_length) == ("normal", "detailed")
    # Every tick posts its name; none ticked is none granted.
    assert sorted(t.name for t in saved.tools) == ["ledger", "save_memory"]
    assert saved.context_modules == []
    assert (await _agent(async_db_session, "helper")).name == "Helper"


# The rest of a form that is saved as it is.
FORM = {
    "name": "Illiana",
    "system_prompt": "You are careful with money.",
    "answer_length": "normal",
    "call_length": "brief",
}


@pytest.mark.usefixtures("illiana")
def test_saving_from_the_chat_stays_in_the_chat(client: TestClient) -> None:
    """Opened from a reply, Save keeps the drawer and the thread where they
    are, instead of navigating to the Agents page."""
    response = client.post(f"{PARTIALS}/agents/illiana", data=FORM | {"stay": "1"})
    assert response.status_code == 200
    assert "HX-Location" not in response.headers
    assert "dialog:close" not in response.headers.get("HX-Trigger-After-Settle", "")
    assert "Saved Illiana" in triggers(response)["toast"]["text"]


@pytest.mark.parametrize(
    ("bad", "said"),
    [
        ({"temperature": "9"}, "between"),  # the registry's own refusal
        ({"temperature": "warm"}, "Temperature"),  # never reaches it
        ({"tools": "teleport"}, "teleport"),
    ],
)
async def test_a_refused_change_is_the_toast_and_saves_nothing(
    client: TestClient,
    illiana: Agent,
    async_db_session: AsyncSession,
    bad: dict[str, str],
    said: str,
) -> None:
    response = client.post(
        f"{PARTIALS}/agents/illiana", data=FORM | {"name": "Illy"} | bad
    )
    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and said in toast["text"]
    saved = await _agent(async_db_session)
    assert (saved.name, saved.temperature) == ("Illiana", 0.3)


@pytest.mark.usefixtures("memory")
def test_memory_lists_modules_and_saved_facts(client: TestClient) -> None:
    html = _get(client, "memory")
    assert "recent_conversations" in _row(html, "#ai-modules", "Recent chats")
    static = _row(html, "#ai-modules", "App map")
    assert "Static text" in static and "Off" in static
    assert "finance" in _row(html, "#ai-facts", "Rent is $2,100")


@pytest.mark.usefixtures("memory")
async def test_a_module_opens_with_its_preview(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    """What it renders now, by the renderer an agent's run uses."""
    async_db_session.add(
        Conversation(
            id="c1",
            user_id=DEFAULT_MEMORY_USER_ID,
            title="Paying rent",
            provider="anthropic",
            model=HAIKU,
        )
    )
    await async_db_session.commit()
    links = [a.get("href") for a in select(_get(client, "memory"), "#ai-modules a")]
    assert any("module=recent_chats" in link for link in links)

    html = client.get(f"{PARTIALS}/modules/recent_chats/drawer").text

    assert "Paying rent" in text(one(html, "#ai-module-preview"))
    assert one(html, "form[data-module] input[name=priority]").get("value") == "10"


@pytest.mark.usefixtures("memory")
async def test_saving_a_module_saves_its_fields(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    """A number cleared is the field's default: the column refuses None. A
    fetcher's module keeps having no text of its own."""
    response = client.post(
        f"{PARTIALS}/modules/recent_chats",
        data={
            "name": "What she knows",
            "priority": "5",
            "token_estimate": "",
            "prompt_content": "Ignored: a fetcher renders this one.",
        },
    )
    assert triggers(response)["toast"]["tone"] == "ok"
    saved = await _module(async_db_session, "recent_chats")
    assert (saved.name, saved.priority) == ("What she knows", 5)
    assert saved.token_estimate == ContextModule.model_fields["token_estimate"].default
    assert (saved.is_active, saved.prompt_content) == (False, None)


@pytest.mark.usefixtures("memory")
async def test_a_static_modules_text_is_saved(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    url = f"{PARTIALS}/modules/app_map"
    form = {"name": "App map", "is_active": "on"}
    client.post(url, data=form | {"prompt_content": "It has a worker."})
    saved = await _module(async_db_session, "app_map")
    assert (saved.prompt_content, saved.is_active) == ("It has a worker.", True)

    refused = client.post(url, data=form | {"prompt_content": ""})
    assert triggers(refused)["toast"]["tone"] == "error"
    kept = await _module(async_db_session, "app_map")
    assert kept.prompt_content == "It has a worker."


async def test_a_stored_zero_is_shown_not_blank(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    """A blank box saves the default, so a zero drawn as blank would be
    replaced by the next save, whatever was edited."""
    await add_agent(async_db_session, "illiana", temperature=0.0)
    html = client.get(f"{PARTIALS}/agents/illiana/drawer").text
    assert one(html, "input[name=temperature]").get("value") == "0.0"


@pytest.mark.usefixtures("memory")
async def test_a_fact_is_corrected(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    form = client.get(f"{PARTIALS}/facts/0/edit").text
    assert "Rent is $2,100" in text(one(form, "textarea[name=fact]"))
    response = client.post(
        f"{PARTIALS}/facts/0", data={"fact": "Rent is $2,200", "category": "personal"}
    )
    assert triggers(response)["toast"]["tone"] == "ok"
    assert await _facts(async_db_session) == [
        ("Rent is $2,200", "personal"),
        ("Prefers short answers", "general"),
    ]


@pytest.mark.usefixtures("memory")
async def test_a_fact_is_forgotten(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    asked = client.get(f"{PARTIALS}/facts/1/confirm-forget").text
    assert select(asked, "button[hx-delete]")
    assert client.delete(f"{PARTIALS}/facts/1").status_code == 204
    assert await _facts(async_db_session) == [("Rent is $2,100", "finance")]
    assert client.delete(f"{PARTIALS}/facts/1").status_code == 404
