"""What stands in a plugin's way: something installed that needs it when it is
removed, and the aegis versions it says it runs on."""

from typing import Any

import pytest

from aegis.core.plugins.compat import (
    check_aegis_version_compat,
    reverse_dependents,
)
from aegis.core.plugins.spec import PluginSpec
from tests._plugins import plugin

INSIGHTS = plugin("insights", required_services=["auth"])
BOTH_PLUGINS = {"_plugins": [{"name": "scraper"}, {"name": "dashboard"}]}


@pytest.mark.parametrize(
    ("removed", "other", "answers", "dependents"),
    [
        ("auth", plugin("ai"), {"include_auth": True, "include_ai": True}, []),
        (
            "auth",
            INSIGHTS,
            {"include_auth": True, "include_insights": True},
            ["insights"],
        ),
        # Not in the project, so nothing of it breaks.
        ("auth", INSIGHTS, {"include_auth": True, "include_insights": False}, []),
        (
            "scraper",
            plugin("dashboard", required_plugins=["scraper"]),
            BOTH_PLUGINS,
            ["dashboard"],
        ),
        (
            "scraper",
            plugin("dashboard", required_plugins=["scraper>=1.0"]),
            BOTH_PLUGINS,
            ["dashboard"],
        ),
        (
            "database",
            plugin("auth", required_components=["database"]),
            {"include_auth": True, "include_database": True},
            ["auth"],
        ),
        # Naming itself is no reason to keep it.
        (
            "auth",
            plugin("auth", required_services=["auth"]),
            {"include_auth": True},
            [],
        ),
    ],
)
def test_what_still_needs_the_one_removed(
    removed: str, other: PluginSpec, answers: dict[str, Any], dependents: list[str]
) -> None:
    assert reverse_dependents(removed, [plugin(removed), other], answers) == dependents


@pytest.mark.parametrize(
    ("wanted", "running"),
    [
        ("", "0.6.11"),
        (">=0.6,<0.8", "0.7.0"),
        (">=0.6,<0.8", "0.7.2"),
        # It names a pre-release, so it takes one, as pip does.
        (">=0.7.0rc1", "0.7.0rc2"),
    ],
)
def test_an_aegis_the_plugin_runs_on(wanted: str, running: str) -> None:
    spec = plugin("scraper", aegis_version=wanted)
    assert check_aegis_version_compat(spec, running) == (True, "")


@pytest.mark.parametrize(
    ("wanted", "running"),
    [
        (">=0.7", "0.6.11"),
        ("<0.7", "0.7.2"),
        # A pre-release is not in a range of stable ones, as pip has it.
        (">=0.6,<0.8", "0.7.0rc1"),
    ],
)
def test_an_aegis_the_plugin_does_not_run_on(wanted: str, running: str) -> None:
    spec = plugin("scraper", aegis_version=wanted)
    compatible, why = check_aegis_version_compat(spec, running)
    assert not compatible
    assert all(said in why for said in ("'scraper'", wanted, running))


def test_a_version_range_that_cannot_be_read() -> None:
    spec = plugin("scraper", aegis_version="not a real spec")
    compatible, why = check_aegis_version_compat(spec, "0.6.11")
    assert not compatible
    assert "invalid aegis_version specifier 'not a real spec'" in why
