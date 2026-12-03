"""The selection check the generated app runs (``app/core/stack_menu``) is
the generator's own, written by ``make parts``: the files are what the
generator renders, and the copy, run alone with no ``aegis`` package,
answers every selection as the CLI does."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

from aegis.blueprints import BLUEPRINTS
from aegis.core import stack_menu_file
from aegis.core.menu import menu
from aegis.core.rules import RULES
from aegis.core.selection import SelectionError, init_command_for

ALONE = """
import json, sys
from app.core.stack_menu import MENU, SelectionError, init_command_for
answers = []
for name, components, services, python_version, blueprint in json.load(sys.stdin):
    try:
        answers.append(init_command_for(
            name, components, services,
            python_version=python_version, blueprint=blueprint,
        ))
    except SelectionError as e:
        answers.append({"rules": e.rules, "missing": e.missing})
print(json.dumps({"answers": answers, "menu": MENU}))
"""


def _selections() -> list[list[str | None]]:
    """Every rule's example, every blueprint, and a few that build."""
    rules = [
        [
            rule.example.get("name", "demo"),
            rule.example.get("components"),
            rule.example.get("services"),
            rule.example.get("python_version"),
            rule.example.get("blueprint"),
        ]
        for rule in RULES
    ]
    return [
        *rules,
        *(["demo", None, None, None, slug] for slug in sorted(BLUEPRINTS)),
        ["demo", "worker[taskiq],scheduler[sqlite]", "ai[sqlite]", None, None],
        ["demo", "database[neon]", "auth[org],insights[per_user]", "3.13", None],
        ["demo", None, "ai[ollama,rag],comms", None, None],
        ["demo", "inference[docker]", "ai[llamacpp,rag,voice]", None, None],
        ["demo", "redis[", None, None, None],
        ["demo", "nope", "auth[nope]", None, None],
    ]


def _here(selection: list[str | None]) -> str | dict[str, list[str]]:
    name, components, services, python_version, blueprint = selection
    try:
        return init_command_for(
            name or "",
            components,
            services,
            python_version=python_version,
            blueprint=blueprint,
        )
    except SelectionError as e:
        return {"rules": e.rules, "missing": e.missing}


def test_the_template_files_are_what_the_generator_renders() -> None:
    rendered = stack_menu_file.render()
    on_disk = {p.name: p.read_text() for p in stack_menu_file.TEMPLATE_DIR.glob("*.py")}
    assert on_disk == rendered, "app/core/stack_menu is stale: run `make parts`"


def test_the_copy_alone_answers_as_the_cli_does(tmp_path: Path) -> None:
    core = tmp_path / "app" / "core"
    shutil.copytree(stack_menu_file.TEMPLATE_DIR, core / "stack_menu")
    (tmp_path / "app" / "__init__.py").touch()
    (core / "__init__.py").touch()
    selections = _selections()
    ran = subprocess.run(
        # -S: no site-packages, so no aegis and nothing installed.
        [sys.executable, "-S", "-c", ALONE],
        input=json.dumps(selections),
        capture_output=True,
        text=True,
        cwd=tmp_path,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr
    alone = json.loads(ran.stdout)
    assert alone["answers"] == [_here(selection) for selection in selections]
    expected = {key: value for key, value in menu().items() if key != "version"}
    assert alone["menu"] == json.loads(json.dumps(expected))
