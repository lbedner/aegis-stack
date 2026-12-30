"""A plugin's own page on the htmx Overseer (``PluginWiring.overseer_pages``),
put at its entry in the rail as each in-tree page is."""

import ast
from typing import Any

import pytest

from aegis.core.plugins.composer import PLUGINS_ANSWER_KEY, serialize_plugin_to_answer
from aegis.core.plugins.spec import OverseerPageWiring, PluginWiring
from tests._plugins import plugin
from tests.core._compose import render


def _sections(*plugins: dict[str, Any]) -> str:
    name = "app/components/web_frontend/overseer_sections.py.jinja"
    text = render(name, **{PLUGINS_ANSWER_KEY: [*plugins]})
    ast.parse(text)
    return text


@pytest.mark.parametrize(
    ("group", "at"), [({}, "services"), ({"group": "components"}, "components")]
)
def test_it_is_in_the_rail_under_its_group(group: dict[str, Any], at: str) -> None:
    page = OverseerPageWiring(
        name="crawler", module="app.x.overseer_crawler", folder="pages", **group
    )
    spec = plugin("crawl4ai", wiring=PluginWiring(overseer_pages=[page]))
    text = _sections(serialize_plugin_to_answer(spec))
    assert "import app.x.overseer_crawler as pages_page" in text
    assert f'pages[("{at}", "crawler")] = SectionedPage(' in text
    assert '"pages", pages_page.SECTIONS, pages_page.section_context' in text


def test_one_added_before_there_were_pages_has_none() -> None:
    older = serialize_plugin_to_answer(plugin("crawl4ai"))
    del older["wiring"]["overseer_pages"]
    assert _sections(older) == _sections()
