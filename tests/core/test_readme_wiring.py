"""What each part says about itself in the generated README.

``aegis.core.catalog_docs`` prints a project's parts from their specs: what
each is, where to reach it, and a service's first steps.
"""

from __future__ import annotations

import re

import pytest

from aegis.core.components import COMPONENTS
from aegis.core.plugins.spec import PluginSpec
from aegis.core.services import SERVICES
from tests.core._templates import APP, PROJECT

ALL_SPECS: dict[str, PluginSpec] = {**COMPONENTS, **SERVICES}


@pytest.mark.parametrize("name", sorted(ALL_SPECS))
def test_it_says_where_to_reach_it(name: str) -> None:
    """A port, a path, or a CLI group, in brackets after what it is."""
    assert ALL_SPECS[name].readme.reach.strip()


REACH_PATHS = [
    (name, path.rstrip("."))
    for name, spec in ALL_SPECS.items()
    for path in re.findall(r"(?<![\w/.])app/[\w./-]+", spec.readme.reach)
]


@pytest.mark.parametrize(("name", "path"), REACH_PATHS)
def test_a_path_it_names_is_one_the_template_has(name: str, path: str) -> None:
    """As written, or rendered from a ``.jinja``."""
    found = (PROJECT / path).exists() or (PROJECT / f"{path}.jinja").exists()
    assert found, f"{name}: no {path} in the template"


def test_the_tasks_commands_are_the_schedulers() -> None:
    """``app/cli/tasks.py`` ships with the scheduler: a project with only a
    worker does not have it."""
    owners = [n for n, spec in ALL_SPECS.items() if "tasks" in spec.readme.cli_groups]
    assert owners == ["scheduler"]
    assert "`tasks`" not in COMPONENTS["worker"].readme.reach


def test_the_scheduler_and_blog_are_reached_where_they_are() -> None:
    """The scheduler is its own compose service, and no page is at /blog."""
    assert "in-process" not in COMPONENTS["scheduler"].readme.reach
    assert "posts at /blog" not in SERVICES["blog"].readme.reach


def test_a_component_has_no_first_step() -> None:
    """They are what the app does. Redis is nothing a new user opens."""
    assert not [n for n, spec in COMPONENTS.items() if spec.readme.first_steps]


CLI_DIR = APP / "cli"
PROJECT_CLI = "uv run <project_slug> "
# ``@x.command(...)`` (any other decorators) ``def fn``: x, its args, fn.
# Each further decorator is one line (``[^\n]``): under DOTALL a ``.*``
# there could span lines and backtrack exponentially (CodeQL py/redos).
COMMAND_DEF = re.compile(
    r"@(\w+)\.command\((.*?)\)[ \t]*\n(?:@[^\n]*\n)*(?:async )?def (\w+)", re.DOTALL
)
SUB_TYPER = re.compile(r"(\w+)\.add_typer\((\w+), name=\"([^\"]+)\"\)")
EXPLICIT_NAME = re.compile(r"^\s*(?:name=)?\"([^\"]+)\"|\bname=\"([^\"]+)\"")


def _group_source(group: str) -> str:
    """The template source of the typer app ``app/cli/main.py`` mounts
    as ``group``: its module, or every file of its package."""
    main = (CLI_DIR / "main.py.jinja").read_text()
    module = re.search(rf"\"{group}\": \(\"app\.cli\.(\w+)\", \"app\"\)", main)
    assert module, f"no CLI group {group!r} in app/cli/main.py's GROUPS"
    name = module.group(1)
    files = [*CLI_DIR.glob(f"{name}.py*"), *(CLI_DIR / name).glob("*.py*")]
    return "\n".join(f.read_text() for f in files)


def _resolves(words: list[str]) -> bool:
    """Whether ``group cmd [sub ...]`` names a command the generated CLI
    has, walking sub-typers; arguments (``<x>``) and options end the path."""
    source = _group_source(words[0])
    subs = {(m[0], m[2]): m[1] for m in SUB_TYPER.findall(source)}
    commands = set()
    for typer_var, args, func in COMMAND_DEF.findall(source):
        named = EXPLICIT_NAME.search(args)
        name = (named.group(1) or named.group(2)) if named else func
        commands.add((typer_var, name.replace("_", "-")))
    typer_var = "app"
    for word in words[1:]:
        if (typer_var, word) in commands:
            return True
        if (typer_var, word) not in subs:
            return False
        typer_var = subs[(typer_var, word)]
    return False


FIRST_STEP_COMMANDS = [
    (name, span)
    for name, spec in SERVICES.items()
    for step in spec.readme.first_steps
    for span in re.findall(r"`([^`]+)`", step)
]


@pytest.mark.parametrize(("service", "command"), FIRST_STEP_COMMANDS)
def test_a_first_step_is_a_command_the_project_has(service: str, command: str) -> None:
    """The first thing a reader types: ``make cli`` never existed and
    neither did ``auth create-user``."""
    assert command.startswith(PROJECT_CLI)
    words = command.removeprefix(PROJECT_CLI).split()
    assert _resolves(words), f"{service} first step `{command}` does not exist"
