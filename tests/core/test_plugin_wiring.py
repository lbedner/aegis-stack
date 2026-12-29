"""A plugin's wiring as the answers file holds it: each entry kept or left
out by its ``when``, in a shape the templates can loop over."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

# From the composer: a plugin author has the wiring shapes in one module.
from aegis.core.plugins.composer import (
    FrontendWidgetWiring,
    HealthCheckWiring,
    RouterWiring,
    SymbolWiring,
    serialize_plugin_to_answer,
    serialize_plugins,
)
from aegis.core.plugins.spec import PluginSpec, PluginWiring
from aegis.core.services import SERVICES
from tests._plugins import plugin


def _spec(*routers: RouterWiring, name: str = "scraper", **fields: Any) -> PluginSpec:
    return plugin(name, wiring=PluginWiring(routers=list(routers)), **fields)


def _mounted(spec: PluginSpec, **given: dict[str, Any]) -> list[str]:
    """The routers that are left, by alias."""
    entry = serialize_plugin_to_answer(spec, **given)
    return [router["alias"] for router in entry["wiring"]["routers"]]


def test_the_whole_entry() -> None:
    """Every key is there for the templates to read, whatever is unset, and
    no predicate: the answers file holds data only."""
    # The verb (``crawl``) is not the name the plugin is installed by.
    spec = _spec(name="crawl4ai", version="0.1.0", verified=False, cli_name="crawl")
    spec.wiring = PluginWiring(
        routers=[RouterWiring(module="api", when=lambda opts: True)],
        dashboard_cards=[FrontendWidgetWiring(module="ui", symbol="Card")],
        settings_mixins=[SymbolWiring(module="conf", symbol="Mixin")],
        health_checks=[HealthCheckWiring(module="hc", symbol="check", label="Crawl")],
    )

    entry = serialize_plugin_to_answer(spec)

    assert entry == {
        "name": "crawl4ai",
        "version": "0.1.0",
        "verified": False,
        "options": {},
        "pyproject_deps": [],
        "docker_services": [],
        "docker_packages": [],
        "docker_steps": [],
        "worker_queues": [],
        "worker_queue_settings": [],
        "cli_name": "crawl",
        "migrations": [],
        "wiring": {
            "routers": [
                {
                    "module": "api",
                    "symbol": "router",
                    "alias": "crawl4ai_router",
                    "prefix": "",
                    "tags": [],
                }
            ],
            "dashboard_cards": [{"module": "ui", "symbol": "Card", "modal_id": None}],
            "dashboard_modals": [],
            "overseer_pages": [],
            "settings_mixins": [{"module": "conf", "symbol": "Mixin"}],
            "deps_providers": [],
            "health_checks": [{"module": "hc", "symbol": "check", "label": "Crawl"}],
            "agent_tools": [],
        },
    }
    json.dumps(entry)


def test_plugins_in_their_order_each_with_its_own_wiring() -> None:
    first, second = plugin("scraper"), plugin("other")
    first.wiring.routers.append(RouterWiring(module="m"))

    entries = serialize_plugins([first, second])

    assert [entry["name"] for entry in entries] == ["scraper", "other"]
    assert [len(entry["wiring"]["routers"]) for entry in entries] == [1, 0]
    # A plugin with no CLI says so.
    assert entries[1]["cli_name"] is None


def test_a_router_gets_an_alias_unless_it_names_one() -> None:
    spec = _spec(
        RouterWiring(module="api"),
        RouterWiring(module="admin", symbol="admin_router"),
        RouterWiring(module="m", alias="custom_alias"),
    )
    assert _mounted(spec) == ["scraper_router", "scraper_admin_router", "custom_alias"]


def _is_x(opts: dict[str, Any]) -> bool:
    return opts.get("engine") == "x"


@pytest.mark.parametrize(
    ("when", "given", "kept"),
    [
        (_is_x, {}, False),
        (_is_x, {"plugin_options": {"engine": "x"}}, True),
        (_is_x, {"plugin_options": {"engine": "y"}}, False),
        # The plugin's own option goes before the project's answer.
        (
            _is_x,
            {"plugin_options": {"engine": "x"}, "project_answers": {"engine": "y"}},
            True,
        ),
        # A predicate that raises leaves its entry out, and only that one.
        (lambda opts: opts["nonexistent"]["attr"], {}, False),
    ],
)
def test_an_entry_is_kept_by_its_predicate(
    when: Callable[[dict[str, Any]], bool], given: dict[str, Any], kept: bool
) -> None:
    spec = _spec(
        RouterWiring(module="m", alias="always"),
        RouterWiring(module="m", alias="gated", when=when),
    )
    assert _mounted(spec, **given) == ["always", *(["gated"] if kept else [])]


def test_the_options_written_are_a_copy() -> None:
    options = {"engine": "playwright"}
    entry = serialize_plugin_to_answer(_spec(), plugin_options=options)
    assert entry["options"] == options
    entry["options"]["engine"] = "mutated"
    assert options == {"engine": "playwright"}


@pytest.mark.parametrize(
    ("service", "answers", "mounted"),
    [
        ("auth", {}, ["auth_router"]),
        ("auth", {"include_oauth": True}, ["auth_router", "oauth_router"]),
        (
            "auth",
            {
                "include_oauth": True,
                "include_auth_guest": True,
                "include_auth_org": True,
            },
            ["auth_router", "oauth_router", "guest_router", "org_router"],
        ),
        ("ai", {"ai_backend": "memory"}, ["ai_router"]),
        # The catalog needs somewhere to be kept, and no Ollama.
        (
            "ai",
            {"ai_backend": "sqlite", "ollama_mode": "none"},
            ["ai_router", "llm_router"],
        ),
        (
            "ai",
            {"ai_backend": "sqlite", "ai_voice": True, "ai_rag": True},
            ["ai_router", "voice_router", "llm_router", "rag_router"],
        ),
        ("blog", {}, ["blog_router"]),
        ("comms", {}, ["comms_router"]),
        ("insights", {}, ["insights_router"]),
        ("payment", {}, ["payment_router", "payment_pages_router"]),
        # Before the meeting routes: /meetings/admin, /people, /search and
        # /series are not ids.
        (
            "meetings",
            {},
            [
                "meetings_search_admin_router",
                "meetings_search_router",
                "meetings_moments_admin_router",
                "meetings_moments_router",
                "meetings_series_admin_router",
                "meetings_series_router",
                "meetings_people_admin_router",
                "meetings_people_router",
                "meetings_admin_router",
                "meetings_router",
            ],
        ),
    ],
)
def test_the_routers_a_service_mounts(
    service: str, answers: dict[str, Any], mounted: list[str]
) -> None:
    assert _mounted(SERVICES[service], project_answers=answers) == mounted
    wiring = SERVICES[service].wiring
    assert (len(wiring.dashboard_cards), len(wiring.dashboard_modals)) == (1, 1)
