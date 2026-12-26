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
import inspect
from typing import Any

import pytest
from jinja2 import Environment, FileSystemLoader

from aegis.constants import AIFrameworks, AnswerKeys, StorageBackends
from aegis.core import post_gen_tasks
from aegis.core.component_files import (
    AI_LIVE_CALLS,
    AI_PERSISTENCE,
    _expand_directories_to_files,
    get_all_owned_paths,
    get_component_files,
    get_copier_defaults,
    get_template_path,
)
from aegis.core.components import COMPONENTS
from aegis.core.services import SERVICES

SPECS = {**SERVICES, **COMPONENTS}


def _answer_groups() -> list[tuple[str, str]]:
    """Every (spec, extras group) pair: each group is a gate."""
    return [
        (name, group)
        for name, spec in SPECS.items()
        for group in (spec.files.extras or {})
    ]


def _init_removals() -> dict[str, set[str]]:
    """Paths ``cleanup_components`` removes under ``if not is_enabled(X)``,
    keyed by X's answer name."""
    tree = ast.parse(inspect.getsource(post_gen_tasks.cleanup_components))
    removals: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        # ``not is_enabled(X)``, alone or as one operand of an ``and``.
        tests = node.test.values if isinstance(node.test, ast.BoolOp) else [node.test]
        negated = [
            t.operand.args[0]
            for t in tests
            if isinstance(t, ast.UnaryOp)
            and isinstance(t.op, ast.Not)
            and isinstance(t.operand, ast.Call)
            and getattr(t.operand.func, "id", None) == "is_enabled"
            and isinstance(t.operand.args[0], ast.Attribute)
        ]
        if len(negated) != 1:
            continue
        answer = getattr(AnswerKeys, negated[0].attr)
        for call in ast.walk(ast.Module(body=node.body, type_ignores=[])):
            if (
                isinstance(call, ast.Call)
                and getattr(call.func, "id", None) in ("remove_file", "remove_dir")
                and isinstance(call.args[1], ast.Constant)
            ):
                removals.setdefault(answer, set()).add(str(call.args[1].value))
    return removals


@pytest.mark.parametrize("answer", sorted(_init_removals()))
def test_what_init_removes_for_an_option_is_that_options_group(answer: str) -> None:
    declared: set[str] = set()
    for spec in SPECS.values():
        declared |= set(
            _expand_directories_to_files((spec.files.extras or {}).get(answer, []))
        )
    removed = set(_expand_directories_to_files(sorted(_init_removals()[answer])))
    # A file no spec owns is the shared-file engine's, which renders it per
    # answer; a spec's file has to be gated in its manifest.
    owned_ungated = (removed - declared) & get_all_owned_paths()
    assert not owned_ungated, (
        f"init removes these when {answer} is off, but their spec copies them "
        f"regardless: {sorted(owned_ungated)}"
    )


@pytest.mark.parametrize(("spec", "group"), _answer_groups())
def test_an_option_that_is_off_adds_none_of_its_files(spec: str, group: str) -> None:
    answers: dict[str, Any] = {
        **get_copier_defaults(),
        AnswerKeys.include_key(spec): True,
        group: False,
        # A persistence group is off on its memory backend.
        AnswerKeys.AI_BACKEND: StorageBackends.MEMORY,
        AnswerKeys.SCHEDULER_BACKEND: StorageBackends.MEMORY,
    }
    gated = set(_expand_directories_to_files(SPECS[spec].files.extras[group]))
    added = set(get_component_files(spec, answers=answers))
    assert not added & gated, sorted(added & gated)[:10]


@pytest.mark.parametrize(("spec", "option"), _answer_groups())
def test_init_without_an_option_leaves_none_of_its_files(
    tmp_path: Any, spec: str, option: str
) -> None:
    """An option off: init removes what its spec lists under it. A memory
    backend is persistence off, so a later ``ai[sqlite]`` brings them."""
    gated = SPECS[spec].files.extras[option]
    for rel in gated:
        # A listed folder gets a file inside it; a listed file is itself.
        path = (
            tmp_path / rel if "." in rel.rsplit("/", 1)[-1] else tmp_path / rel / "x.py"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    post_gen_tasks.cleanup_components(
        tmp_path,
        {
            **get_copier_defaults(),
            AnswerKeys.include_key(spec): True,
            option: False,
        },
    )
    assert not [rel for rel in gated if (tmp_path / rel).exists()]


def test_a_persisted_ai_adds_its_tables_and_a_memory_one_does_not() -> None:
    gated = set(
        _expand_directories_to_files(SERVICES["ai"].files.extras[AI_PERSISTENCE])
    )
    answers = {**get_copier_defaults(), AnswerKeys.AI: True}

    memory = set(get_component_files("ai", answers=answers))
    sqlite = set(
        get_component_files("ai", answers={**answers, AnswerKeys.AI_BACKEND: "sqlite"})
    )

    assert not memory & gated
    assert "app/services/ai/models/agents/__init__.py" in sqlite & gated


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
        **get_copier_defaults(),
        AnswerKeys.AI: True,
        AnswerKeys.include_key("htmx"): True,
        AnswerKeys.AI_FRAMEWORK: framework,
        AnswerKeys.AI_BACKEND: backend,
        AnswerKeys.AI_VOICE: voice,
    }
    calls = _expand_directories_to_files(SERVICES["ai"].files.extras[AI_LIVE_CALLS])
    speech = "app/services/ai/domains/voice/tts/service.py"
    for rel in (*calls, speech):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("x = 1\n")

    post_gen_tasks.cleanup_components(tmp_path, answers)
    added = get_component_files("ai", answers=answers)

    assert {rel for rel in calls if (tmp_path / rel).exists()} == (
        set(calls) if ships else set()
    )
    assert set(calls) & set(added) == (set(calls) if ships else set())
    assert (tmp_path / speech).exists() is voice
    assert (speech in added) is voice
    dockerfile = _render("Dockerfile.jinja", answers)
    assert ("app.services.ai.domains.voice.cascade" in dockerfile) is ships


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
    rendered = _render(f"{rel}.jinja", answers)
    assert bool(rendered.strip()) is ships


def _render(rel: str, answers: dict[str, Any]) -> str:
    env = Environment(loader=FileSystemLoader(str(get_template_path())))
    template = env.get_template(f"{{{{ project_slug }}}}/{rel}")
    return template.render({**get_copier_defaults(), **answers})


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
    assert "api.auth" in _render(router, had)
    assert "api.auth" not in _render(router, left)
    assert not [key for key, value in left.items() if value is True]
