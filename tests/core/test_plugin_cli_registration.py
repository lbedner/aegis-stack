"""
Plugin CLI verb registration in the generated project's ``app/cli/main.py``.

A plugin declaring ``cli_name`` ships an ``app/cli/<cli_name>.py`` module
exposing a typer ``app``; the generated project's CLI entrypoint registers
it in ``GROUPS`` (loaded when run) so ``<project> <cli_name> ...`` works the
same way the in-tree ``auth`` / ``llm`` subcommands do.

``app/cli/main.py`` is a shared file: no component/service manifest
claims it, so it falls into the render-diff engine's scope automatically
(``get_shared_scope``) and the block below re-renders whenever a plugin is
added or removed.
"""

from __future__ import annotations

import ast

import pytest

from aegis.core.component_files import get_template_path
from aegis.core.plugins.composer import PLUGINS_ANSWER_KEY, serialize_plugin_to_answer
from aegis.core.plugins.spec import PluginKind, PluginSpec
from aegis.core.render_diff import build_template_env

CLI_MAIN = "{{ project_slug }}/app/cli/main.py.jinja"


def _groups(plugins: dict[str, str | None]) -> dict[str, tuple[str, str]]:
    """The ``GROUPS`` of a project with these plugins and their verbs."""
    answers = [
        serialize_plugin_to_answer(
            PluginSpec(
                name=name,
                kind=PluginKind.SERVICE,
                description="x",
                version="0.1.0",
                verified=False,
                cli_name=verb,
            )
        )
        for name, verb in plugins.items()
    ]
    template = build_template_env(get_template_path()).get_template(CLI_MAIN)
    for node in ast.parse(template.render({PLUGINS_ANSWER_KEY: answers})).body:
        if isinstance(node, ast.AnnAssign) and ast.unparse(node.target) == "GROUPS":
            assert node.value is not None
            return ast.literal_eval(node.value)
    raise AssertionError("app/cli/main.py has no GROUPS")


@pytest.mark.parametrize(
    ("plugins", "added"),
    [
        # The verb, not the name it installs as.
        ({"crawl4ai": "crawl"}, {"crawl": ("app.cli.crawl", "app")}),
        # Its module cannot have a hyphen: the import would fail, and the
        # loader reads that as a stack without the command.
        ({"web-scraper": "web-scrape"}, {"web-scrape": ("app.cli.web_scrape", "app")}),
        (
            {"crawl4ai": "crawl", "reporter": "report"},
            {
                "crawl": ("app.cli.crawl", "app"),
                "report": ("app.cli.report", "app"),
            },
        ),
        ({"metrics": None}, {}),
    ],
)
def test_a_plugins_verb_joins_the_projects_own(
    plugins: dict[str, str | None], added: dict[str, tuple[str, str]]
) -> None:
    own = _groups({})

    assert own["health"] == ("app.cli.health", "app")
    assert _groups(plugins) == own | added
