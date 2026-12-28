"""A plugin's spec, for a test that is about one or two of its fields."""

from typing import Any

from aegis.core.plugins.spec import PluginKind, PluginSpec


def plugin(name: str = "scraper", **said: Any) -> PluginSpec:
    said = {"kind": PluginKind.SERVICE, "description": "", **said}
    return PluginSpec(name=name, **said)
