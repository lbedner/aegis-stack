"""The mcp component: what of it a stack gets, and what it grants.

Each call an outside assistant makes is kept in the component's own table
where there is a database, and is a log line where there is none.
"""

from pathlib import Path
from typing import Any

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core.components import COMPONENTS, MCP_SIGN_IN_FILES
from aegis.core.migration_generator import (
    get_services_needing_migrations,
)
from tests.core._compose import render, setting
from tests.core.conftest import init_answers, left_by_init

# With a database: the record, and tokens. A token is a row, and needs no
# person: without auth it is the operator's.
KEPT = {
    path
    for path in COMPONENTS[ComponentNames.MCP].files.extras[AnswerKeys.DATABASE]
    if path not in MCP_SIGN_IN_FILES
}
SIGN_IN = set(MCP_SIGN_IN_FILES)


@pytest.mark.parametrize(
    ("components", "services", "left"),
    [
        # Given the URL alone, an agent sends someone to the app's login and
        # an Allow page: that takes a person, a page and a database.
        (("database", "htmx", "mcp"), ("auth",), KEPT | SIGN_IN),
        (("database", "htmx", "mcp"), (), KEPT),
        (("database", "mcp"), ("auth",), KEPT),
        (("database", "mcp"), (), KEPT),
        (("htmx", "mcp"), (), set()),
        (("mcp",), (), set()),
    ],
)
def test_the_files_init_leaves(
    tmp_path: Path,
    components: tuple[str, ...],
    services: tuple[str, ...],
    left: set[str],
) -> None:
    found = left_by_init(tmp_path, KEPT | SIGN_IN, *components, services=services)
    assert found == left


@pytest.mark.parametrize("database", [True, False])
def test_its_record_is_migrated_with_a_database(database: bool) -> None:
    answers = init_answers(*["database"] * database, "mcp")
    assert ("mcp" in get_services_needing_migrations(answers)) is database


@pytest.mark.parametrize("finance", [True, False])
@pytest.mark.parametrize(
    ("answers", "runs_code"),
    [
        ({"ai_framework": "pydantic-ai", "ai_backend": "sqlite"}, True),
        ({"ai_framework": "pydantic-ai", "ai_backend": "memory"}, False),
        ({"ai_framework": "langchain", "ai_backend": "sqlite"}, False),
        ({"include_ai": False}, False),
    ],
)
def test_what_it_grants(
    answers: dict[str, Any], runs_code: bool, finance: bool
) -> None:
    """Never nothing: what is wrong, what broke, what led up to it and what
    the app is are on every stack. ``run_code`` is the AI service's code mode,
    pydantic-ai with agents it keeps, and needs no finance."""
    on = {"include_mcp": True, "include_ai": True, "include_finance": finance}
    granted = setting("app/core/config.py.jinja", "MCP_TOOLS", **{**on, **answers})
    assert {"health", "errors", "logs", "ontology"} <= set(granted)
    assert ("ledger" in granted) is finance
    assert ("run_code" in granted) is runs_code


def test_adding_it_leaves_the_lifespan_alone() -> None:
    """``aegis add`` merges with the file as the installed version renders it,
    so a gate near the lifespan's ``yield`` conflicts in a project another
    version made. MCP's own runs from its startup and shutdown hooks."""

    def lifespan(mcp: bool) -> str:
        main = "app/integrations/main.py.jinja"
        text = render(main, include_auth=True, include_mcp=mcp)
        return text.partition("async def lifespan(")[2].partition("\ndef ")[0]

    assert lifespan(True) == lifespan(False)
    # 0.15.0 shipped without the line before it, and every project has it.
    assert "\n\n    yield\n" in lifespan(False)


@pytest.mark.parametrize(
    ("database", "over"), [(False, "over stdio"), (True, "over stdio and HTTP")]
)
def test_its_subtitle_says_how_it_is_reached(database: bool, over: str) -> None:
    """HTTP takes a token, and a token takes a database."""
    ui = "app/services/system/ui.py.jinja"
    text = render(ui, include_mcp=True, include_database=database)
    assert f'ComponentName.MCP: "Outside assistants, {over}",' in text
