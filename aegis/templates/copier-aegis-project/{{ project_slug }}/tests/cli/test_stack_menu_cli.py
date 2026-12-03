"""``stack-menu``: the ``stack_menu`` tool's answers from a shell, as
JSON a program reads; a refused selection exits 1."""

import json

from typer.testing import CliRunner

from app.cli.stack_menu import app

runner = CliRunner()


def test_show_is_the_menu_or_one_part() -> None:
    menu = json.loads(runner.invoke(app, ["show"]).stdout)
    assert any(part["name"] == "worker" for part in menu["components"])
    part = json.loads(runner.invoke(app, ["show", "ai"]).stdout)
    assert part["name"] == "ai" and part["options"]
    assert runner.invoke(app, ["show", "nope"]).exit_code != 0


def test_check_is_the_command_or_the_rules() -> None:
    built = runner.invoke(app, ["check", "-s", "ai[sqlite]", "-n", "shop"])
    assert built.exit_code == 0
    assert " init shop " in json.loads(built.stdout)["command"]
    blocked = runner.invoke(app, ["check", "-c", "redis", "-s", "auth"])
    assert blocked.exit_code == 1
    assert json.loads(blocked.stdout)["missing"] == ["database"]
