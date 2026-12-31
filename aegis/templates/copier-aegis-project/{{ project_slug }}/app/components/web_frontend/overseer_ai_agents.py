"""The Overseer AI page's Agents and Memory sections.

Agents: the agent registry, each agent's definition edited in the drawer
(persona, sampling, model pin, active, and its grants: its tools and
context modules, ticked).

Memory: the context modules an agent opts into, edited in the drawer beside
a preview of what the module renders right now (the only way to tell a
working fetcher from a silently empty one), and the facts saved about the
user, corrected and forgotten.

Split from ``overseer_ai`` (imported when a section is asked for); both
registries exist only with a persistence backend.
"""

from typing import Any

from . import chat_models
from .overseer_ai_common import PARTIALS, section_url
from .overseer_logs import options
from .rendering import drawer_state, form_number, status_cell

AGENT_PARAM = "agent"
MODULE_PARAM = "module"
# A module's sources (``module_sources``), as the Memory tab names them.
_SOURCE_LABELS = {
    "static": "Static text",
    "subject": "Text per subject",
    "fetcher": "Fetcher: {fetch_function}",
}


def agents_url(**query: str | None) -> str:
    return section_url("agents", **query)


def agent_drawer_url(slug: str) -> str:
    return f"{PARTIALS}/agents/{slug}/drawer"


async def agent_rows(db: Any) -> list[dict[str, Any]]:
    """Every agent in the registry, as the admin surfaces serialize it."""
    from app.services.ai.service import list_agents, serialize_agent

    return [serialize_agent(a) for a in await list_agents(session=db)]


async def agent_row(db: Any, slug: str) -> dict[str, Any] | None:
    return next((a for a in await agent_rows(db) if a["slug"] == slug), None)


def _active(row: dict[str, Any]) -> dict[str, str]:
    """An agent's or a module's on/off badge."""
    return (
        status_cell("Active", "ok")
        if row.get("is_active")
        else status_cell("Off", "muted")
    )


def _row(agent: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": {"label": agent["name"], "url": agents_url(agent=agent["slug"])},
        "slug": agent["slug"],
        "category": agent.get("category"),
        "model": agent.get("model_id") or "Default",
        "state": _active(agent),
        "tools": len(agent.get("tools") or []),
        "modules": len(agent.get("context_modules") or []),
    }


async def agents_context(db: Any, query: Any) -> dict[str, Any]:
    wanted = query.get(AGENT_PARAM) or ""
    return drawer_state(AGENT_PARAM, agent_drawer_url(wanted) if wanted else None) | {
        "rows": [_row(a) for a in await agent_rows(db)]
    }


async def agent_context(db: Any, slug: str) -> dict[str, Any] | None:
    """One agent for the drawer's editor, or None when there is no such agent."""
    from app.services.ai.service import answer_levels, grantable

    agent = await agent_row(db, slug)
    if agent is None:
        return None
    offered = await grantable(db)
    return {
        "agent": agent,
        "save_url": f"{PARTIALS}/agents/{slug}",
        "model_choices": await chat_models.model_choices(db, agent.get("model_id")),
        "lengths": [
            {"id": level, "name": level.title()} for level in await answer_levels(db)
        ],
        "tool_options": options(
            [(name, name) for name in offered.tools], agent.get("tools") or []
        ),
        "module_options": options(
            offered.modules, agent.get("context_modules") or []
        ),
        "grants": [
            (
                "Knowledge bases",
                ", ".join(map(str, agent.get("knowledge_base_ids") or [])) or None,
            ),
            ("Extends", agent.get("extends")),
        ],
    }


def _number_or_default(
    model: type[Any], field: str, raw: str | None, label: str, kind: type = int
) -> Any:
    """A form number, or the model field's own default when the box is blank:
    the columns refuse None. Raises ``ValueError`` on a number that is not one."""
    value = form_number(raw, label, kind)
    return model.model_fields[field].default if value is None else value


def parse_agent_form(
    form: dict[str, str], tools: list[str], modules: list[str]
) -> dict[str, Any]:
    """The editor's fields as registry changes: blanks are "unset" (None),
    numbers are numbers, an unticked box is off, and the grants are the
    ``tools`` and ``modules`` ticked. Raises ``ValueError`` on a number
    that is not one."""
    from app.services.ai.service import Agent

    return {
        "name": (form.get("name") or "").strip(),
        "description": (form.get("description") or "").strip() or None,
        "category": (form.get("category") or "").strip() or None,
        "model_id": (form.get("model_id") or "").strip() or None,
        "temperature": _number_or_default(
            Agent, "temperature", form.get("temperature"), "Temperature", float
        ),
        "max_tokens": _number_or_default(
            Agent, "max_tokens", form.get("max_tokens"), "Max tokens"
        ),
        "system_prompt": form.get("system_prompt") or None,
        "is_active": form.get("is_active") == "on",
        "code_mode": form.get("code_mode") == "on",
        "answer_length": form.get("answer_length"),
        "call_length": form.get("call_length"),
        "tools": tools,
        "context_modules": modules,
    }


def memory_url(**query: str | None) -> str:
    return section_url("memory", **query)


async def module_rows(db: Any) -> list[dict[str, Any]]:
    """Every context module, active or not, in render order."""
    from app.services.ai.service import list_context_modules, serialize_context_module

    modules = await list_context_modules(db, active_only=False)
    return [serialize_context_module(m) for m in modules]


async def module_row(db: Any, slug: str) -> dict[str, Any] | None:
    return next((m for m in await module_rows(db) if m["slug"] == slug), None)


async def render_preview(db: Any, slug: str) -> str | None:
    """What the module hands an agent now, rendered by the real renderer."""
    from app.services.ai.service import DEFAULT_MEMORY_USER_ID, render_context_modules

    return await render_context_modules(
        [slug], user_id=DEFAULT_MEMORY_USER_ID, session=db
    )


async def fact_rows(db: Any) -> list[Any]:
    """The facts saved about the user, each with the index that addresses it."""
    from app.services.ai.service import DEFAULT_MEMORY_USER_ID, list_user_facts

    return await list_user_facts(DEFAULT_MEMORY_USER_ID, session=db)


async def memory_context(db: Any, query: Any) -> dict[str, Any]:
    from app.core.formatting import format_relative_time

    from .rendering import hx_dialog

    wanted = query.get(MODULE_PARAM) or ""
    modules = await module_rows(db)
    return drawer_state(
        MODULE_PARAM, f"{PARTIALS}/modules/{wanted}/drawer" if wanted else None
    ) | {
        "modules": [
            {
                "name": {"label": m["name"], "url": memory_url(module=m["slug"])},
                "category": m.get("category"),
                "source": " + ".join(
                    _SOURCE_LABELS[s].format(**m) for s in m["sources"]
                ),
                "priority": m.get("priority"),
                "tokens": m.get("token_estimate"),
                "state": _active(m),
            }
            for m in modules
        ],
        "facts": [
            {
                "fact": f.fact,
                "category": f.category,
                "saved": format_relative_time(f.saved_at),
                "edit": hx_dialog(f"{PARTIALS}/facts/{f.index}/edit", "data-write"),
                "forget": hx_dialog(
                    f"{PARTIALS}/facts/{f.index}/confirm-forget", "data-write"
                ),
            }
            for f in await fact_rows(db)
        ],
    }


async def module_context(db: Any, slug: str) -> dict[str, Any] | None:
    """One module for the drawer: its editor and its live preview."""
    module = await module_row(db, slug)
    if module is None:
        return None
    return {
        "module": module,
        "save_url": f"{PARTIALS}/modules/{slug}",
        "preview": await render_preview(db, slug),
    }


def parse_module_form(form: dict[str, str], static: bool) -> dict[str, Any]:
    """The module editor as registry changes. Only a static module's text is
    editable here; a fetcher's output is code. Raises ``ValueError`` on a
    number that is not one."""
    from app.services.ai.service import ContextModule

    changes: dict[str, Any] = {
        "name": (form.get("name") or "").strip(),
        "description": (form.get("description") or "").strip() or None,
        "category": (form.get("category") or "").strip() or None,
        "priority": _number_or_default(
            ContextModule, "priority", form.get("priority"), "Priority"
        ),
        "token_estimate": _number_or_default(
            ContextModule,
            "token_estimate",
            form.get("token_estimate"),
            "Token estimate",
        ),
        "is_active": form.get("is_active") == "on",
    }
    if static:
        changes["prompt_content"] = form.get("prompt_content") or None
    return changes
