"""Plugins found by the entry points of installed packages: their specs, and
the commands they add to ``aegis``. One that is broken, or takes a name that is
taken, is left out with a warning, and the rest still work."""

from types import SimpleNamespace
from typing import Any

import pytest
import typer

from aegis.__main__ import _mount_plugin_cli_apps
from aegis.core.plugins import discovery
from aegis.core.plugins.discovery import (
    clear_cache,
    discover_plugin_cli_apps,
    discover_plugins,
)
from aegis.core.plugins.spec import PluginSpec
from tests._plugins import plugin

# The names a plugin's pyproject.toml registers under.
SPECS = "aegis.plugins"
COMMANDS = "aegis.plugins.cli"


def _raises() -> PluginSpec:
    raise RuntimeError("kaboom")


ALPHA, BETA = plugin("alpha"), plugin("beta")
APP, OTHER_APP = typer.Typer(), typer.Typer()


@pytest.fixture(autouse=True)
def nothing_found_yet() -> None:
    clear_cache()


def _register(
    monkeypatch: pytest.MonkeyPatch, group: str, loads: dict[str, Any]
) -> list[str]:
    """Installed packages register ``loads`` by name under ``group``, an
    error being one that fails to import; the groups looked up."""
    asked: list[str] = []

    def load(what: Any) -> Any:
        if isinstance(what, Exception):
            raise what
        return what

    def entry_points(group: str) -> list[SimpleNamespace]:
        asked.append(group)
        return registered.get(group, [])

    registered = {
        group: [
            SimpleNamespace(name=name, value=f"{name}:it", load=lambda w=what: load(w))
            for name, what in loads.items()
        ]
    }
    monkeypatch.setattr(discovery, "entry_points", entry_points)
    return asked


def _assert_warned(capsys: pytest.CaptureFixture[str], warnings: list[str]) -> None:
    lines = capsys.readouterr().err.splitlines()
    assert all(text in line for text, line in zip(warnings, lines, strict=True))


@pytest.mark.parametrize(
    ("loads", "found", "warnings"),
    [
        ({}, [], []),
        ({"a": lambda: ALPHA}, [ALPHA], []),
        ({"a": lambda: ALPHA, "b": lambda: BETA}, [ALPHA, BETA], []),
        # The spec itself, in place of what makes it.
        ({"a": ALPHA}, [ALPHA], []),
        (
            {"bad": ImportError("boom"), "a": lambda: ALPHA},
            [ALPHA],
            ["failed to import 'bad:it' for 'bad': boom"],
        ),
        (
            {"bad": _raises, "a": lambda: ALPHA},
            [ALPHA],
            ["calling 'bad:it' for 'bad' raised: kaboom"],
        ),
        (
            {"bad": lambda: {"not": "a spec"}},
            [],
            ["'bad' ('bad:it') returned dict, expected PluginSpec"],
        ),
        # The first to take a name has it, and Aegis's own come before any.
        (
            {"first": ALPHA, "second": plugin("alpha", description="another")},
            [ALPHA],
            ["'second' collides with an existing plugin from 'first'"],
        ),
        (
            {"evil": plugin("auth")},
            [],
            ["'auth' declared by entry point 'evil' collides with an in-tree service"],
        ),
    ],
)
def test_the_plugins_found(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    loads: dict[str, Any],
    found: list[PluginSpec],
    warnings: list[str],
) -> None:
    _register(monkeypatch, SPECS, loads)
    assert discover_plugins() == found
    _assert_warned(capsys, warnings)


@pytest.mark.parametrize(
    ("loads", "found", "warnings"),
    [
        ({}, {}, []),
        ({"scraper": APP}, {"scraper": APP}, []),
        ({"init": APP}, {}, ["'init' collides with a reserved core command"]),
        (
            {"bad": "not an app"},
            {},
            ["'bad' ('bad:it') returned str, expected typer.Typer"],
        ),
        (
            {"bad": ImportError("boom")},
            {},
            ["failed to import CLI plugin 'bad:it' for 'bad': boom"],
        ),
    ],
)
def test_the_commands_found(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    loads: dict[str, Any],
    found: dict[str, typer.Typer],
    warnings: list[str],
) -> None:
    _register(monkeypatch, COMMANDS, loads)
    assert discover_plugin_cli_apps(reserved_names={"init"}) == found
    _assert_warned(capsys, warnings)


def test_plugins_are_looked_up_once(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = _register(monkeypatch, SPECS, {"a": ALPHA})
    discover_plugins().clear()  # a caller's list is its own
    assert discover_plugins() == [ALPHA]
    assert asked == [SPECS]

    clear_cache()
    discover_plugins()
    assert asked == [SPECS, SPECS]


def test_commands_are_looked_up_once_whatever_names_are_taken(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _register(monkeypatch, COMMANDS, {"alpha": APP, "beta": OTHER_APP})
    assert discover_plugin_cli_apps(reserved_names={"alpha"}) == {"beta": OTHER_APP}
    assert discover_plugin_cli_apps(reserved_names={"beta"}) == {"alpha": APP}
    assert discover_plugin_cli_apps() == {"alpha": APP, "beta": OTHER_APP}
    assert asked == [COMMANDS]


@pytest.mark.parametrize(
    ("loads", "groups"),
    [
        ({}, ["plugins"]),
        # The names of Aegis's own commands and groups are taken.
        ({"init": APP, "plugins": APP, "scraper": APP}, ["plugins", "scraper"]),
    ],
)
def test_commands_are_added_to_aegis(
    monkeypatch: pytest.MonkeyPatch, loads: dict[str, Any], groups: list[str]
) -> None:
    aegis = typer.Typer()
    aegis.command(name="init")(lambda: None)
    aegis.add_typer(OTHER_APP, name="plugins")
    _register(monkeypatch, COMMANDS, loads)
    _mount_plugin_cli_apps(aegis)
    assert [group.name for group in aegis.registered_groups] == groups
