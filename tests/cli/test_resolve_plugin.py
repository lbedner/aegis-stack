"""``aegis add <plugin>`` finds the package a plugin's files are in."""

from importlib.metadata import EntryPoint

import pytest

from aegis.commands.add import _resolve_plugin
from tests._plugins import plugin

SPEC = plugin("scraper")


def get_spec() -> object:
    return SPEC


@pytest.mark.parametrize("exposed", ["SPEC", "get_spec"])
def test_it_is_the_package_of_the_entry_point_whose_spec_has_the_name(
    monkeypatch: pytest.MonkeyPatch, exposed: str
) -> None:
    """The spec itself, or what makes it. The entry point and the package may
    each be called something else; one that does not load is passed over."""
    points = [
        EntryPoint("scraper", "not_installed:SPEC", "aegis.plugins"),
        EntryPoint("other", f"{__name__}:{exposed}", "aegis.plugins"),
    ]
    monkeypatch.setattr("importlib.metadata.entry_points", lambda **_: points)
    monkeypatch.setattr("aegis.commands.add.discover_plugins", lambda: [SPEC])

    assert _resolve_plugin("scraper[playwright]") == (SPEC, __name__.split(".")[0])
    assert _resolve_plugin("nope") is None
