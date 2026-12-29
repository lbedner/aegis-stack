"""``aegis plugins update``: which plugins it updates, and what it says of the
rest. What an update writes is test_manual_updater_plugins.py's."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from aegis.core.manual_updater import ManualUpdater, UpdateResult
from aegis.core.plugins.spec import PluginSpec
from tests._plugins import plugin

from .test_utils import CLITestResult, run_aegis_command

OLD, NEW = "0.0.0", "9.9.9"
IMPOSSIBLE = ">=99.0"
# An update a conflict holds back, and one that fails.
HELD = {"success": True, "held": "Resolve app/main.py"}
FAILED = {"success": False, "error_message": "boom"}

# What the updater was asked for: each plugin's options, by its name.
Asked = dict[str, dict[str, Any] | None]
Update = Callable[..., tuple[CLITestResult, Asked]]


@pytest.fixture
def update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Update:
    """Run it on a project that records ``plugins``, where pip has every
    spec of ``installed``. The updater answers success, or what ``results``
    says of that plugin."""

    def run(
        *args: str,
        plugins: list[Any],
        installed: list[PluginSpec] | None = None,
        results: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[CLITestResult, Asked]:
        answers = {"project_slug": "demo", "_commit": None, "_plugins": plugins}
        (tmp_path / ".copier-answers.yml").write_text(yaml.safe_dump(answers))
        specs = {spec.name: (spec, f"aegis_{spec.name}") for spec in installed or []}
        asked: Asked = {}

        def add_plugin(
            _self: object,
            spec: PluginSpec,
            plugin_module_name: str,
            plugin_options: dict[str, Any] | None,
        ) -> UpdateResult:
            assert plugin_module_name == f"aegis_{spec.name}"
            asked[spec.name] = plugin_options
            said = (results or {}).get(spec.name, {"success": True})
            return UpdateResult(component=spec.name, **said)

        monkeypatch.setattr("aegis.commands.plugins._resolve_installed_spec", specs.get)
        monkeypatch.setattr(ManualUpdater, "add_plugin", add_plugin)
        result = run_aegis_command(
            "plugins", "update", *args, "--yes", "--project-path", str(tmp_path)
        )
        return result, asked

    return run


def _recorded(name: str, version: str = OLD, **more: Any) -> dict[str, Any]:
    return {"name": name, "version": version, **more}


@pytest.mark.parametrize(
    ("args", "plugins", "code", "said"),
    [
        ([], [_recorded("one")], 1, ["Pass a plugin name or use --all"]),
        (["one", "--all"], [_recorded("one")], 1, ["either a plugin name OR --all"]),
        (["two"], [_recorded("one")], 1, ["not installed in this project"]),
        # Recorded, and pip no longer has it.
        (["one"], [_recorded("one")], 1, ["not currently pip-installed"]),
        (["--all"], [], 0, ["No plugins are installed"]),
        # As they were recorded once: said, not silently dropped.
        (
            ["--all"],
            ["one>=1.0"],
            0,
            ["Skipping legacy string-shaped", "one>=1.0", "aegis add"],
        ),
    ],
)
def test_what_there_is_nothing_to_update_for(
    update: Update, args: list[str], plugins: list[Any], code: int, said: list[str]
) -> None:
    result, asked = update(*args, plugins=plugins)

    assert result.returncode == code
    assert [text for text in said if text not in result.stdout + result.stderr] == []
    assert asked == {}


def test_every_plugin_is_updated_with_its_options_or_said_not_to_be(
    update: Update,
) -> None:
    """One that is held is not updated yet; none stops the rest."""
    result, asked = update(
        "--all",
        plugins=[
            _recorded("held"),
            _recorded("broken"),
            _recorded("current", version=NEW),
            _recorded("clean", options={"mode": "x"}),
        ],
        installed=[
            plugin(name, version=NEW) for name in ("held", "broken", "current", "clean")
        ],
        results={"held": HELD, "broken": FAILED},
    )

    assert asked == {"held": None, "broken": None, "clean": {"mode": "x"}}
    assert result.returncode == 1
    out = result.stdout
    assert f"{OLD} → {NEW}" in out
    assert "Updated: 1" in out and f"clean → {NEW}" in out
    assert "Resolve app/main.py" in out and f"held → {NEW}" not in out
    assert f"already at {NEW}" in out
    assert "Failed: 1" in result.stderr and "broken: boom" in result.stderr


def test_an_update_that_is_held_is_no_failure(update: Update) -> None:
    result, _ = update(
        "held",
        plugins=[_recorded("held")],
        installed=[plugin("held", version=NEW)],
        results={"held": HELD},
    )
    assert result.returncode == 0


def test_only_the_plugin_named_is_updated(update: Update) -> None:
    result, asked = update(
        "one",
        plugins=[_recorded("one"), _recorded("two")],
        installed=[plugin(name, version=NEW) for name in ("one", "two")],
    )
    assert (result.returncode, asked) == (0, {"one": None})


def test_a_plugin_for_another_aegis_is_refused_unless_forced(update: Update) -> None:
    project: dict[str, Any] = {
        "plugins": [_recorded("one")],
        "installed": [plugin("one", version=NEW, aegis_version=IMPOSSIBLE)],
    }

    refused, asked = update("one", **project)
    assert (refused.returncode, asked) == (1, {})
    assert f"requires aegis {IMPOSSIBLE}" in refused.stderr

    forced, asked = update("one", "--force", **project)
    assert (forced.returncode, asked) == (0, {"one": None})
    assert "Forcing update despite version mismatch" in forced.stdout


def test_a_plugin_with_tables_is_refused_while_the_stack_holds_its_database(
    update: Update, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("aegis.commands.plugins.stack_holds_sqlite", lambda _path: True)

    result, asked = update(
        "--all",
        plugins=[_recorded("tables"), _recorded("none")],
        installed=[
            plugin("tables", version=NEW, migrations=[object()]),
            plugin("none", version=NEW),
        ],
    )

    assert (result.returncode, asked) == (1, {"none": None})
    assert "make stop" in result.stderr
