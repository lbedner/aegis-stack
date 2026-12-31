"""An option that is off ships none of its files, whichever path adds them.

``init`` removes an option's files in ``post_gen_tasks.cleanup_components``;
``aegis add`` / ``add-service`` copy what the spec's ``FileManifest`` says.
The two drifted: RAG's chat context modules and voice's speech router were
removed by init but sat in the always-copied ``app/services/ai`` tree, and a
gated group inside a spec's own primary directory was never subtracted, so
adding ``ai`` without voice copied the whole voice package.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

import pytest

from aegis.constants import AIFrameworks, AnswerKeys, StorageBackends
from aegis.core import post_gen_tasks
from aegis.core.component_files import (
    AI_LIVE_CALLS,
    AI_PYDANTIC,
    _expand_directories_to_files,
    get_all_owned_paths,
    get_component_files,
    get_template_path,
)
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES
from tests._files import read_tree, write_tree
from tests.core._compose import render
from tests.core.conftest import maximal_answers, minimal_answers

SPECS = {**SERVICES, **COMPONENTS}
TEMPLATE = get_template_path() / "{{ project_slug }}"


def _answer_groups() -> list[tuple[str, str]]:
    """Every (spec, extras group) pair: each group is a gate."""
    return [
        (name, group) for name, spec in SPECS.items() for group in spec.files.extras
    ]


@pytest.mark.parametrize(("spec", "group"), _answer_groups())
def test_an_option_that_is_off_ships_none_of_its_files(
    tmp_path: Path, spec: str, group: str
) -> None:
    """By init or by add, and both leave the same."""
    # A persistence group is off on its memory backend, Copier's default.
    answers = {**minimal_answers(spec), group: False}
    if group == AI_PYDANTIC:
        answers[AnswerKeys.AI_FRAMEWORK] = AIFrameworks.LANGCHAIN
    every = get_component_files(spec, full=True)
    write_tree(tmp_path, dict.fromkeys(every, "x = 1\n"))
    post_gen_tasks.cleanup_components(tmp_path, answers)
    left = set(read_tree(tmp_path))
    added = set(get_component_files(spec, answers=answers))

    assert not added & set(
        _expand_directories_to_files(SPECS[spec].files.extras[group])
    )
    assert left <= added
    # What add copies for each engine, it then keeps one of. The goals' test
    # is of two parts, and renders empty without both.
    engines = ("_taskiq.py", "_dramatiq.py")
    more = {path for path in added - left if not path.endswith(engines)}
    assert more <= {"tests/services/test_goal_service.py"}


@pytest.mark.parametrize(
    ("spec", "path", "with_it"),
    [
        (
            "mcp",
            "app/components/backend/startup/mcp_lifespan.py",
            {"include_database": True},
        ),
        ("mcp", "app/components/mcp/http.py", {"include_database": True}),
        ("deploy", "app/cli/deploy_cli.py", {"include_database": True}),
        ("deploy", "app/components/deploy/models.py", {"include_database": True}),
        (
            "deploy",
            "app/cli/deploy_drill.py",
            {"include_database": True, "include_scheduler": True},
        ),
        ("scheduler", "app/cli/tasks.py", {"scheduler_backend": "sqlite"}),
        ("scheduler", "app/cli/tasks.py", {"scheduler_backend": "postgres"}),
        (
            "scheduler",
            "app/services/scheduler/execution_log.py",
            {"scheduler_backend": "sqlite"},
        ),
        ("ai", "app/components/backend/api/llm/routes.py", {"ai_backend": "sqlite"}),
        ("ai", "app/services/ai/models/agents/__init__.py", {"ai_backend": "sqlite"}),
        ("ai", "app/cli/rag/shared.py", {"ai_rag": True}),
    ],
)
def test_a_file_that_needs_an_option(
    spec: str, path: str, with_it: dict[str, Any]
) -> None:
    """Named here, so that one dropped from its group is seen: the lists the
    test above reads would both lose it."""
    answers = minimal_answers(spec)
    assert path not in get_component_files(spec, answers=answers)
    assert path in get_component_files(spec, answers={**answers, **with_it})


@pytest.mark.parametrize(
    ("framework", "backend", "voice", "ships"),
    [
        (AIFrameworks.PYDANTIC_AI, "sqlite", True, True),
        (AIFrameworks.PYDANTIC_AI, "postgres", True, True),
        (AIFrameworks.LANGCHAIN, "sqlite", True, False),
        (AIFrameworks.LANGCHAIN, "postgres", True, False),
        (AIFrameworks.PYDANTIC_AI, StorageBackends.MEMORY, True, False),
        (AIFrameworks.PYDANTIC_AI, "sqlite", False, False),
    ],
)
def test_live_calls_ship_with_pydantic_ai_voice_and_a_database(
    tmp_path: Any, framework: str, backend: str, voice: bool, ships: bool
) -> None:
    """A call is a Pydantic AI session: LangChain does not install the
    package its path imports, and builds no agent to run one. Init,
    ``aegis add`` and the image, which fetches a call's models, agree."""
    answers = {
        **minimal_answers("ai", "htmx"),
        AnswerKeys.AI_FRAMEWORK: framework,
        AnswerKeys.AI_BACKEND: backend,
        AnswerKeys.AI_VOICE: voice,
    }
    calls = _expand_directories_to_files(SERVICES["ai"].files.extras[AI_LIVE_CALLS])
    speech = "app/services/ai/domains/voice/tts/service.py"
    write_tree(tmp_path, dict.fromkeys([*calls, speech], "x = 1\n"))

    post_gen_tasks.cleanup_components(tmp_path, answers)
    added = get_component_files("ai", answers=answers)

    assert {rel for rel in calls if (tmp_path / rel).exists()} == (
        set(calls) if ships else set()
    )
    assert set(calls) & set(added) == (set(calls) if ships else set())
    assert (tmp_path / speech).exists() is voice
    assert (speech in added) is voice
    dockerfile = render("Dockerfile.jinja", **answers)
    assert ("app.services.ai.domains.voice.cascade" in dockerfile) is ships


def _imports(source: str, package: str) -> bool:
    """Whether importing the module imports ``package``."""
    found = [
        name
        for node in ast.parse(source).body
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else [alias.name for alias in node.names]
        )
    ]
    return any(name.split(".")[0] == package for name in found)


@pytest.mark.parametrize("backend", [StorageBackends.MEMORY, StorageBackends.SQLITE])
def test_adding_ai_on_langchain_brings_nothing_of_pydantic_ais(backend: str) -> None:
    """It does not install the package. A test that skips without it may
    come."""
    answers = maximal_answers() | {
        AnswerKeys.AI_FRAMEWORK: AIFrameworks.LANGCHAIN,
        AnswerKeys.AI_BACKEND: backend,
        AnswerKeys.AI_VOICE: True,
        AnswerKeys.AI_RAG: True,
    }
    modules = {
        rel: (TEMPLATE / rel).read_text()
        if (TEMPLATE / rel).exists()
        else render(f"{rel}.jinja", **answers)
        for rel in get_component_files("ai", answers=answers)
        if rel.endswith(".py")
    }
    assert not [
        rel
        for rel, source in modules.items()
        if _imports(source, "pydantic_ai") and 'importorskip("pydantic_ai' not in source
    ]


@pytest.mark.parametrize(
    "rel", ["app/core/github.py", "tests/_github.py", "tests/core/test_github.py"]
)
@pytest.mark.parametrize(
    ("answers", "ships"),
    [
        ({}, False),
        # On by default, so alone it says nothing: insights is what asks it.
        ({AnswerKeys.INSIGHTS_GITHUB: True}, False),
        ({AnswerKeys.INSIGHTS: True, AnswerKeys.INSIGHTS_GITHUB: False}, False),
        ({AnswerKeys.INSIGHTS: True, AnswerKeys.INSIGHTS_GITHUB: True}, True),
        ({AnswerKeys.AUTH: True, AnswerKeys.AUTH_OAUTH: True}, True),
        ({AnswerKeys.include_key("runner"): True}, True),
    ],
)
def test_the_github_client_ships_where_something_calls_github(
    rel: str, answers: dict[str, Any], ships: bool
) -> None:
    """Three parts share it, so no spec owns it: its own gate decides, and
    an empty render is no file (``sweep_empty_stubs``)."""
    assert rel not in get_all_owned_paths()
    rendered = render(f"{rel}.jinja", **answers)
    assert bool(rendered.strip()) is ships


def test_removing_auth_takes_its_options_with_it() -> None:
    """Left on, ``include_oauth`` kept the router's import of a module the
    removal had deleted: the app did not start."""
    had = {
        AnswerKeys.AUTH: True,
        AnswerKeys.AUTH_LEVEL: "org",
        AnswerKeys.AUTH_RBAC: True,
        AnswerKeys.AUTH_ORG: True,
        AnswerKeys.AUTH_OAUTH: True,
        AnswerKeys.AUTH_GUEST: True,
    }
    left = {**had, AnswerKeys.AUTH: False, **SERVICES["auth"].reset_answers_on_remove}
    router = "app/components/backend/api/routing.py.jinja"
    assert "api.auth" in render(router, **had)
    assert "api.auth" not in render(router, **left)
    assert not [key for key, value in left.items() if value is True]


@pytest.mark.parametrize("answers", [minimal_answers(), maximal_answers()])
def test_every_page_the_docs_menu_links_is_there(
    tmp_path: Path, answers: dict[str, Any]
) -> None:
    """``docs/components`` once went with the last component, its load
    testing page still in the menu."""
    nav = render("mkdocs.yml.jinja", **answers).split("\nnav:")[1].split("\n\n")[0]
    linked = {f"docs/{page}" for page in re.findall(r"\S+\.md", nav)}
    ships = {
        str(page.relative_to(TEMPLATE)).removesuffix(".jinja")
        for page in (TEMPLATE / "docs").rglob("*.md*")
    }
    write_tree(tmp_path, dict.fromkeys(ships, "# a page\n"))
    post_gen_tasks.cleanup_components(tmp_path, answers)
    # The rest are written by ``scripts/gen_docs.py``.
    assert linked & ships
    assert linked & ships <= set(read_tree(tmp_path))
