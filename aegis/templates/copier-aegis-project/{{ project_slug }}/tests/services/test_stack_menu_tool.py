"""The ``stack_menu`` tool: the parts ``aegis init`` offers, one part
whole, and a selection checked into the command that builds it or the
rules that block it. The command comes from the check, never from a
model."""

import pytest

from app.core.stack_menu import MENU
from app.core.tools import get_tool, result_data
from app.services.system import stack_menu
from app.services.system.stack_menu import Blocked, Buildable, Menu, Part


async def test_no_arguments_is_the_menu_in_brief() -> None:
    found = await stack_menu.stack_menu()
    assert isinstance(found, Menu)
    assert [part.name for part in found.services] == [
        part["name"] for part in MENU["services"]
    ]
    ai = next(part for part in found.services if part.name == "ai")
    assert "providers" in ai.options
    assert [rule.name for rule in found.rules] == [r["name"] for r in MENU["rules"]]
    assert found.python.default in found.python.versions
    assert found.guide == stack_menu.GUIDE


async def test_a_part_comes_whole() -> None:
    found = await stack_menu.stack_menu(part="ai")
    assert isinstance(found, Part)
    providers = next(o for o in found.options if o.name == "providers")
    assert "anthropic" in providers.choices
    with pytest.raises(ValueError, match="worker"):
        await stack_menu.stack_menu(part="nope")


async def test_a_selection_that_builds_is_its_command_and_its_parts() -> None:
    found = await stack_menu.stack_menu(services="ai[anthropic,rag]", name="shop")
    assert isinstance(found, Buildable)
    assert "inference[no_chat,embeddings]" in found.components
    assert found.services == ["ai[anthropic,rag]"]
    assert found.command.startswith("uvx aegis-stack init shop ")


async def test_a_selection_init_refuses_says_why_and_what_would_do() -> None:
    found = await stack_menu.stack_menu(components="redis", services="auth")
    assert isinstance(found, Blocked)
    assert found.missing == ["database"]
    assert "database" in found.rules[0]
    assert "error" not in result_data(found)


async def test_a_blank_is_not_given_and_a_version_alone_is_a_selection() -> None:
    assert isinstance(await stack_menu.stack_menu(components="", name=""), Menu)
    found = await stack_menu.stack_menu(python_version="3.13")
    assert isinstance(found, Buildable)
    assert f" init {stack_menu.DEFAULT_NAME} " in found.command


def test_it_is_a_read_anyone_may_ask() -> None:
    tool = get_tool("stack_menu")
    assert tool.effect == "read" and not tool.admin
