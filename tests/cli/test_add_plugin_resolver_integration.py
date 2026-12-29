"""``aegis add <plugin>``: what the plugin requires is installed before it.

The updater is stood in for and records its calls: this is about what is
asked of it, and in which order. The plan itself:
``core/test_plugin_resolver.py``.
"""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from aegis.core.manual_updater import UpdateResult
from aegis.core.plugins.spec import PluginSpec
from tests._git import repo
from tests._plugins import plugin

from ._project import answers_only
from .test_utils import run_aegis_command

NEEDS_AUTH = plugin("dash", required_services=["auth"])


@pytest.fixture
def updater(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Each part it is asked to add goes in."""
    updater = MagicMock()
    for add in (updater.add_component, updater.add_service, updater.add_plugin):
        add.return_value = UpdateResult(component="", success=True)
    monkeypatch.setattr("aegis.commands.add.ManualUpdater", lambda _project: updater)
    monkeypatch.setattr("aegis.core.plugins.resolver.discover_plugins", lambda: [])
    return updater


def _add(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    spec: PluginSpec,
    *,
    says: str = "",
    **answers: Any,
) -> tuple[int, str]:
    """``aegis add`` of ``spec``, ``says`` typed at its question if there is
    any: its exit code, and what it printed."""
    monkeypatch.setattr(
        "aegis.commands.add._resolve_plugin", lambda _name: (spec, "a_module")
    )
    project = repo(answers_only(tmp_path, **answers))
    command = ["add", spec.name, "--project-path", str(project)]
    result = run_aegis_command(*command, *([] if says else ["--yes"]), says=says)
    return result.returncode, result.stdout + result.stderr


def _added(updater: MagicMock) -> list[tuple[str, Any]]:
    """Each add asked of ``updater``: how, and what."""
    return [
        (name, args[0] if args else kwargs["spec"])
        for name, args, kwargs in updater.method_calls
        if name.startswith("add_")
    ]


def test_what_it_requires_goes_in_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updater: MagicMock
) -> None:
    """A service through ``add_service``, which makes its tables, and what the
    service requires before that. The slow end (``uv sync``, ``make fix``) runs
    once for all of them."""
    code, said = _add(tmp_path, monkeypatch, NEEDS_AUTH)

    assert code == 0, said
    assert "auth" in said
    assert _added(updater) == [
        ("add_component", "database"),
        ("add_service", "auth"),
        ("add_plugin", NEEDS_AUTH),
    ]
    adds = [call for call in updater.method_calls if call[0].startswith("add_")]
    assert [kwargs["run_post_gen"] for _, _, kwargs in adds] == [False] * 3
    updater.run_post_generation_tasks.assert_called_once()


def test_a_level_it_requires_upgrades_the_service_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updater: MagicMock
) -> None:
    code, said = _add(
        tmp_path,
        monkeypatch,
        plugin(required_services=["auth[org]"]),
        include_database=True,
        include_auth=True,
        auth_level="basic",
    )
    assert code == 0, said
    assert updater.add_service.call_args.args == ("auth", {"auth_level": "org"})


@pytest.mark.parametrize(
    ("requires", "answers", "said"),
    [
        (
            {"required_services": ["ai[langchain]"]},
            {"include_ai": True, "ai_framework": "pydantic-ai"},
            "langchain",
        ),
        ({"required_plugins": ["base"]}, {}, "pip install aegis-stack-base"),
    ],
)
def test_what_cannot_be_met_is_refused_before_anything_is_added(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    updater: MagicMock,
    requires: dict[str, Any],
    answers: dict[str, Any],
    said: str,
) -> None:
    code, output = _add(tmp_path, monkeypatch, plugin(**requires), **answers)
    assert (code, said in output) == (1, True), output
    assert _added(updater) == []


def test_a_requirement_with_tables_needs_the_database_free(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updater: MagicMock
) -> None:
    """The plugin has no tables; auth, which it brings, does."""
    monkeypatch.setattr("aegis.cli.validation.stack_holds_sqlite", lambda *_: True)
    code, said = _add(tmp_path, monkeypatch, NEEDS_AUTH)
    assert (code, "make stop" in said) == (1, True), said
    assert _added(updater) == []


def test_a_requirement_held_by_a_conflict_stops_before_the_plugin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updater: MagicMock
) -> None:
    """Its tables are not made yet: the plugin would start on none."""
    updater.add_service.return_value = UpdateResult(
        component="auth", success=True, held="settle it first"
    )
    code, said = _add(tmp_path, monkeypatch, NEEDS_AUTH)
    assert (code, "settle it first" in said) == (1, True), said
    updater.add_plugin.assert_not_called()


def test_no_to_the_one_question_adds_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, updater: MagicMock
) -> None:
    """What it requires is part of what is asked about, not added before."""
    code, said = _add(tmp_path, monkeypatch, NEEDS_AUTH, says="n\n")
    assert (code, "auth" in said) == (0, True), said
    assert updater.method_calls == []
