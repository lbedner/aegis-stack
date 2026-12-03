"""The generator's menu (``aegis menu``) and its check of a selection
(``aegis.core.selection``): what the menu accepts is a command ``init``
accepts, what it refuses ``init`` refuses for the same rule, and the text
listings say what the JSON says."""

import json
import re
import shlex
from pathlib import Path

import pytest

from aegis.blueprints import BLUEPRINTS
from aegis.core.components import COMPONENTS
from aegis.core.menu import menu
from aegis.core.selection import (
    SelectionError,
    blueprint_flags,
    checked_selection,
    init_command_for,
    project_name_rule,
)
from aegis.core.services import SERVICES

from .test_utils import run_aegis_command


def _flags(command: str) -> dict[str, str]:
    """``--components``/``--services`` of an init command."""
    words = shlex.split(command)
    return {
        flag[2:]: words[i + 1]
        for i, flag in enumerate(words)
        if flag in ("--components", "--services")
    }


def test_the_menu_lists_every_part_with_what_its_brackets_take() -> None:
    data = json.loads(run_aegis_command("menu").stdout)
    assert [p["name"] for p in data["components"]] == list(COMPONENTS)
    assert [p["name"] for p in data["services"]] == list(SERVICES)
    database = next(p for p in data["components"] if p["name"] == "database")
    assert database["options"][0]["choices"] == ["sqlite", "postgres", "neon"]
    ai = next(p for p in data["services"] if p["name"] == "ai")
    assert {o["name"] for o in ai["options"]} >= {"framework", "backend", "providers"}


@pytest.mark.parametrize("slug", sorted(BLUEPRINTS))
def test_an_accepted_selection_yields_a_command_that_rebuilds_it(slug: str) -> None:
    command = init_command_for("demo", *blueprint_flags(slug))
    flags = _flags(command)
    # Every component it brings spelled out, so the command checks again
    # with --components given and comes back the same stack.
    again = _flags(
        init_command_for("demo", flags.get("components"), flags.get("services"))
    )
    assert set(again["components"].split(",")) == set(flags["components"].split(","))
    assert again.get("services") == flags.get("services")


def test_a_selection_comes_back_with_what_it_brings() -> None:
    command = init_command_for("demo", "worker[taskiq],scheduler[sqlite]", "ai[sqlite]")
    components = _flags(command)["components"].split(",")
    assert {"redis", "database[sqlite]", "worker[taskiq]"} <= set(components)


@pytest.mark.parametrize(
    ("components", "services", "rule"),
    [
        ("database[mysql]", None, "Unknown value 'mysql' in database[...]"),
        ("worker[celery]", None, "Unknown value 'celery' in worker[...]"),
        ("nonsense", None, "Unknown component: nonsense"),
        (None, "nonsense", "Unknown services: nonsense"),
        ("redis[", None, "Invalid component name format"),
        ("scheduler[sqlite],database[postgres]", None, "scheduler"),
        (None, "ai[bogus]", "Invalid ai service syntax"),
        (None, "insights[per_user]", "requires service 'auth'"),
        ("redis", "auth", "Service 'auth' requires component 'database'"),
    ],
)
def test_init_refuses_what_the_menu_refuses_for_the_same_rule(
    components: str | None, services: str | None, rule: str, tmp_path: Path
) -> None:
    with pytest.raises(SelectionError) as refused:
        init_command_for("demo", components, services)
    assert any(rule in r for r in refused.value.rules)

    args = ["demo", "--no-interactive", "--yes", "--output-dir", str(tmp_path)]
    args += ["--components", components] if components else []
    args += ["--services", services] if services else []
    result = run_aegis_command("init", *args)
    assert result.returncode == 1
    assert rule in re.sub(r"\s+", " ", result.stdout + result.stderr)


def test_a_refusal_names_what_would_satisfy_it() -> None:
    with pytest.raises(SelectionError) as refused:
        init_command_for("demo", "redis", "auth")
    assert "database" in refused.value.missing


def test_a_name_init_refuses_is_refused() -> None:
    with pytest.raises(SelectionError):
        init_command_for("aegis", None, "auth")


@pytest.mark.parametrize("kind", ["components", "services"])
def test_the_text_listing_says_what_the_json_says(kind: str) -> None:
    text = run_aegis_command(kind).stdout
    for part in menu()[kind]:
        if part["group"] == "core":
            continue
        assert re.search(rf"^\s+{re.escape(part['name'])}\s+- ", text, re.M), part
        for dep in part["requires"]:
            assert dep in text, (part["name"], dep)


def test_the_menu_lists_the_python_versions_and_the_blueprints() -> None:
    """What ``init`` takes beyond components and services."""
    from aegis.config.defaults import (
        DEFAULT_PYTHON_VERSION,
        SUPPORTED_PYTHON_VERSIONS,
    )

    data = menu()
    assert data["python"] == {
        "versions": list(SUPPORTED_PYTHON_VERSIONS),
        "default": DEFAULT_PYTHON_VERSION,
    }
    assert [b["slug"] for b in data["blueprints"]] == sorted(BLUEPRINTS)
    for listed in data["blueprints"]:
        components, services = blueprint_flags(listed["slug"])
        assert ",".join(listed["components"]) == (components or "")
        assert ",".join(listed["services"]) == (services or "")


def test_a_python_version_rides_in_the_command_or_is_refused() -> None:
    from aegis.config.defaults import SUPPORTED_PYTHON_VERSIONS

    oldest = SUPPORTED_PYTHON_VERSIONS[0]
    command = init_command_for("demo", None, "auth", python_version=oldest)
    assert f"--python-version {oldest}" in command
    assert "--python-version" not in init_command_for("demo", None, "auth")
    with pytest.raises(SelectionError, match="2.7"):
        init_command_for("demo", None, "auth", python_version="2.7")


@pytest.mark.parametrize("slug", sorted(BLUEPRINTS))
def test_a_blueprint_is_the_selection_it_stands_for(slug: str) -> None:
    """Spelled out, so the command needs no blueprint to rebuild it; flags
    given beside it win, as ``init`` has it."""
    spelled = init_command_for("demo", *blueprint_flags(slug))
    assert init_command_for("demo", None, None, blueprint=slug) == spelled
    own = _flags(init_command_for("demo", None, "blog", blueprint=slug))
    assert own["services"] == "blog"


def test_an_unknown_blueprint_is_refused() -> None:
    with pytest.raises(SelectionError, match="nope"):
        init_command_for("demo", None, None, blueprint="nope")


def test_a_version_alone_is_checked_and_a_refused_service_option_is_refused() -> None:
    result = run_aegis_command("menu", "--python-version", "2.7")
    assert result.returncode == 1 and "2.7" in result.stdout
    with pytest.raises(SelectionError, match="not both"):
        init_command_for("demo", None, "ai[rag,embed_server,embed_in_process]")
    with pytest.raises(SelectionError, match="database"):
        init_command_for("demo", "redis", "auth[rbac]")
    with pytest.raises(SelectionError, match="nope|Unknown"):
        init_command_for("demo", None, "auth", blueprint="")


def test_the_command_is_built_from_the_checked_selection() -> None:
    """What an agent in a stack shows beside the command: the parts it builds."""
    components, services = checked_selection("demo", None, "ai[sqlite]")
    assert "database[sqlite]" in components and services == ["ai[sqlite]"]


@pytest.mark.parametrize("name", ["--help", "-rf", "a\n"])
def test_a_name_the_shell_would_misread_is_refused(name: str) -> None:
    """The name is put in a command to paste: never an option, never a
    second line."""
    assert project_name_rule(name)
    assert project_name_rule("my-app_2") is None
