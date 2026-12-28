"""``aegis plugins``: ``list``, ``info`` and ``search``.

There is no ``plugins install``: ``pip install`` puts the bytes on disk and
``aegis add`` puts the plugin in a project.
"""

from pathlib import Path
from typing import Any
from urllib.error import URLError

import pytest
import typer
from typer.testing import CliRunner, Result

from aegis.commands.plugins import _resolve_answers, plugins_app
from aegis.core.plugins.spec import PluginSpec
from tests._plugins import plugin
from tests._urlopen import answer_urlopen

CRAWL4AI = {
    "name": "aegis-stack-crawl4ai",
    "install_name": "crawl4ai",
    "summary": "Web crawling and scraping",
    "latest_version": "0.1.0",
    "verified": True,
    "aegis_version": "aegis-stack>=0.13.1",
    "detail_url": "/plugins/aegis-stack-crawl4ai",
}
URLOPEN = "aegis.core.plugins.registry.urlopen"


@pytest.fixture(autouse=True)
def installed(monkeypatch: pytest.MonkeyPatch) -> list[PluginSpec]:
    """The external plugins found: none but those a test adds."""
    found: list[PluginSpec] = []
    commands = "aegis.commands.plugins"
    monkeypatch.setattr(f"{commands}.discover_plugins", lambda: found)
    monkeypatch.setattr(f"{commands}.discover_plugin_cli_apps", lambda reserved: {})
    return found


def _plugin(name: str = "scraper", **said: Any) -> PluginSpec:
    return plugin(name, **{"version": "0.1.0", **said})


def _run(*args: str) -> Result:
    # Wide enough that no table cell is folded.
    return CliRunner().invoke(plugins_app, args, env={"COLUMNS": "300"})


def _shown(*args: str) -> str:
    """What a command that works prints, its columns' padding taken out."""
    result = _run(*args)
    assert result.exit_code == 0, result.output
    return " ".join(result.stdout.split())


def test_the_list_without_external_plugins() -> None:
    shown = _shown("list")
    assert "In-tree (first-party)" in shown
    assert "● │ auth │ 0.0.0 │ service │ first-party (in-tree)" in shown
    assert "No external plugins installed." in shown


def test_the_list_has_the_projects_own_first_then_by_name(
    installed: list[PluginSpec],
) -> None:
    installed += [_plugin("scraper"), _plugin("alpha")]
    shown = _shown("list")
    parts = ("In-tree", " auth ", "External plugins", " alpha ", " scraper ")
    places = [shown.index(part) for part in parts]
    assert places == sorted(places)
    assert "No external plugins" not in shown


@pytest.mark.parametrize(
    ("answers", "status"),
    [
        (None, "· │ run with --project-path or from inside a project"),
        ("{}", "⚠ │ requires component 'backend' (not enabled)"),
        ("include_backend: true", "✓ │ ready to add"),
    ],
)
def test_the_list_says_whether_a_plugin_goes_with_the_project(
    installed: list[PluginSpec], tmp_path: Path, answers: str | None, status: str
) -> None:
    installed.append(_plugin(required_components=["backend"]))
    if answers is not None:
        (tmp_path / ".copier-answers.yml").write_text(answers)
    marker, detail = status.split(" │ ")
    row = f"{marker} │ scraper │ 0.1.0 │ service │ {detail}"
    assert row in _shown("list", "--project-path", str(tmp_path))


def test_the_info_of_one_of_aegis_own() -> None:
    shown = _shown("info", "auth")
    for text in (
        "auth 0.0.0 (first-party)",
        # Rich reads brackets as markup, unless they are escaped.
        "python-jose[cryptography]",
        "Options",
        "│ level [single] choices: basic, rbac, org default: basic",
        "│ engine [single] choices: sqlite, postgres default: — (has auto_requires)",
        "Migrations: 4 ",
        "Compat ● first-party (in-tree)",
    ):
        assert text in shown


def test_the_info_of_an_external_plugin(installed: list[PluginSpec]) -> None:
    installed.append(_plugin(verified=False))
    assert "scraper 0.1.0 (community, unverified)" in _shown("info", "scraper")


def test_the_info_of_no_plugin_fails() -> None:
    result = _run("info", "nope")
    assert result.exit_code == 1
    assert "No plugin named 'nope' is installed." in result.stdout


@pytest.mark.parametrize("args", [("list", "--verbose"), ("info", "scraper")])
def test_brackets_in_a_description_are_shown(
    installed: list[PluginSpec], args: tuple[str, ...]
) -> None:
    installed.append(_plugin(description="ships [scary] markup tags"))
    assert "ships [scary] markup tags" in _shown(*args)


@pytest.mark.parametrize(
    ("plugin", "surfaces"),
    [
        # What it adds to a project, and what it adds to ``aegis``.
        (_plugin("crawl", cli_name="crawl"), "Project CLI: crawl aegis CLI: none"),
        (_plugin("tools"), "Project CLI: none aegis CLI: aegis tools"),
        # ``aegis init`` is taken, so the plugin's is not mounted.
        (_plugin("init"), "Project CLI: none aegis CLI: none"),
    ],
)
def test_the_info_names_both_of_a_plugins_commands(
    monkeypatch: pytest.MonkeyPatch,
    installed: list[PluginSpec],
    plugin: PluginSpec,
    surfaces: str,
) -> None:
    def mounted(reserved: set[str]) -> dict[str, typer.Typer]:
        return {name: typer.Typer() for name in {"tools", "init"} - reserved}

    monkeypatch.setattr("aegis.commands.plugins.discover_plugin_cli_apps", mounted)
    installed.append(plugin)
    assert surfaces in _shown("info", plugin.name)


def _directory(monkeypatch: pytest.MonkeyPatch, *plugins: dict[str, Any]) -> list[str]:
    """The public directory answers with ``plugins``; the urls it is asked."""
    return answer_urlopen(monkeypatch, URLOPEN, {"plugins": plugins})


def test_a_search_lists_matches_and_how_to_add_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _directory(monkeypatch, CRAWL4AI)
    shown = _shown("search", "crawl")
    assert asked == ["https://aegis-stack.io/api/v1/plugins?q=crawl"]
    assert (
        "· │ crawl4ai │ 0.1.0 │ verified │ aegis-stack>=0.13.1 "
        "│ Web crawling and scraping" in shown
    )
    assert "pip install aegis-stack-crawl4ai && aegis add crawl4ai" in shown


def test_a_search_marks_what_is_installed(
    monkeypatch: pytest.MonkeyPatch, installed: list[PluginSpec]
) -> None:
    _directory(monkeypatch, CRAWL4AI)
    installed.append(_plugin("crawl4ai"))
    shown = _shown("search")
    assert "✓ │ crawl4ai │ 0.1.0 │ verified, installed │" in shown
    assert "pip install" not in shown


def test_a_search_without_a_match_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    _directory(monkeypatch)
    assert _shown("search", "nothing") == "No plugins match 'nothing'."


def test_a_search_without_the_directory_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    answer_urlopen(monkeypatch, URLOPEN, URLError("no route to host"))
    result = _run("search", "crawl")
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "no route to host" in result.output
    assert "Browse it at https://aegis-stack.io/plugins" in result.output


def test_answers_that_cannot_be_read_are_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The rest of the list is still of use."""
    answers = tmp_path / ".copier-answers.yml"
    answers.write_text("include_auth: true\nbroken_block:\n\tkey: value\n")
    assert _resolve_answers(tmp_path) is None
    warning = capsys.readouterr().err
    assert f"Could not read {answers}: " in warning
    assert "Compat checks will be skipped." in warning


def test_no_project_is_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _resolve_answers(tmp_path) is None
    assert capsys.readouterr().err == ""
