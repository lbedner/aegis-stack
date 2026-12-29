"""What the selection of ``aegis init`` makes of the answers it is given.

``Answers`` stands in for the screens. The same rules behind the guided
screens: ``test_guided.py``; the quick prompts and a scheduler:
``test_interactive_scheduler.py``.
"""

from collections.abc import Callable
from typing import Any
from unittest.mock import patch

import pytest

from aegis.cli.interactive import (
    ProjectSelection,
    get_ollama_mode_selection,
    interactive_ai_service_config,
    run_project_selection,
    set_ollama_mode_selection,
)
from aegis.constants import ComponentNames
from aegis.core.components import COMPONENTS
from aegis.core.plugins.spec import PluginSpec
from aegis.core.services import SERVICES
from aegis.i18n import t

ITS_DATABASE = "its database"  # the one question that is about no part

DEFAULTS: dict[str, Any] = {
    "choose_worker_backend": "arq",
    "choose_scheduler_backend": "memory",
    "choose_database_engine": ("sqlite", None),
    "choose_postgres_provider": "container",
    "choose_inference_placement": "host",
    "choose_inference_speech": "none",
    "choose_inference_hearing": "none",
    "choose_inference_embeddings": "none",
    "choose_rag_embedding": True,
    "configure_auth": "basic",
    "configure_ai": ("memory", "pydantic-ai", ["public"], False, False),
}


class Answers:
    """Yes to the parts named in ``yes``, by name so that a new part moves
    none of them, and ``chosen`` over the defaults."""

    def __init__(self, *yes: str, **chosen: Any) -> None:
        self.yes = yes
        self.chosen = {**DEFAULTS, **chosen}
        self.questions: dict[str, str] = {}
        self.choices: list[tuple[Any, ...]] = []

    def confirm(
        self, prompt: str, *, default: bool = True, context: PluginSpec | None = None
    ) -> bool:
        part = context.name if context else ITS_DATABASE
        assert part not in self.questions, f"{part} is asked about twice"
        self.questions[part] = prompt
        return part in self.yes

    def __getattr__(self, name: str) -> Callable[..., Any]:
        def answer(*args: Any, **kwargs: Any) -> Any:
            if name in self.chosen:
                self.choices.append((name, *args, *kwargs.values()))
            return self.chosen.get(name)

        return answer


def select(ui: Any) -> ProjectSelection:
    return run_project_selection(ui)


@pytest.mark.parametrize(
    ("yes", "chosen", "components", "services", "not_asked"),
    [
        # The worker brings redis; the database is the scheduler's, and is
        # AI's too, whatever its own screen says.
        pytest.param(
            ("worker", "scheduler", "auth", "ai", "blog"),
            {
                "choose_worker_backend": "taskiq",
                "choose_scheduler_backend": "postgres",
                "configure_auth": "rbac",
                "configure_ai": ("sqlite", "langchain", ["openai"], True, False),
            },
            ["redis", "worker[taskiq]", "scheduler[postgres]", "database[postgres]"],
            ["auth[rbac]", "blog", "ai[postgres,langchain,openai,rag]"],
            {"redis", "database", ITS_DATABASE},
            id="full-stack",
        ),
        pytest.param(("redis",), {}, ["redis"], [], {ITS_DATABASE}, id="redis"),
        pytest.param(("auth", ITS_DATABASE), {}, [], ["auth[basic]"], set(), id="auth"),
        pytest.param(("auth",), {}, [], [], set(), id="auth-without-its-database"),
        pytest.param(
            ("database", "auth"),
            {},
            ["database"],
            ["auth[basic]"],
            {ITS_DATABASE},
            id="auth-beside-a-database",
        ),
    ],
)
def test_what_the_answers_select(
    yes: tuple[str, ...],
    chosen: dict[str, Any],
    components: list[str],
    services: list[str],
    not_asked: set[str],
) -> None:
    ui = Answers(*yes, **chosen)
    state = select(ui)
    assert (state.components, state.services) == (components, services)
    every = {*ComponentNames.INFRASTRUCTURE_ORDER, *SERVICES, ITS_DATABASE}
    assert every - set(ui.questions) == not_asked


def test_a_database_on_neon_is_postgres_to_whatever_shares_it() -> None:
    ui = Answers("database", "ai", choose_database_engine=("postgres", "neon"))
    state = select(ui)
    assert state.components == ["database[neon]"]
    assert (state.database_engine, state.postgres_provider) == ("postgres", "neon")
    assert state.services == ["ai[postgres,pydantic-ai,public]"]


@pytest.mark.parametrize(
    ("chosen", "component"),
    [
        ({}, "inference"),
        ({"placement": "docker"}, "inference[docker]"),
        ({"speech": "kokoro_fastapi"}, "inference[kokoro_fastapi]"),
        (
            {"speech": "kokoro_fastapi", "hearing": "speaches"},
            "inference[kokoro_fastapi,speaches]",
        ),
        (
            {"placement": "docker", "hearing": "speaches", "embeddings": "embeddings"},
            "inference[docker,speaches,embeddings]",
        ),
    ],
)
def test_the_servers_chosen_for_inference(
    chosen: dict[str, str], component: str
) -> None:
    ui = Answers(
        "inference", **{f"choose_inference_{of}": is_ for of, is_ in chosen.items()}
    )
    assert select(ui).components == [component]
    assert [name for (name,) in ui.choices] == [
        "choose_inference_placement",
        "choose_inference_speech",
        "choose_inference_hearing",
        "choose_inference_embeddings",
    ]


@pytest.mark.parametrize(
    ("providers", "inference", "out", "embeds_with", "options"),
    [
        (["openai"], False, True, "openai", "openai,rag"),
        # It has no embedding model of its own.
        (["anthropic"], False, True, "embeddings", "anthropic,rag"),
        (
            ["anthropic"],
            False,
            False,
            "embeddings",
            "anthropic,rag,embed_in_process",
        ),
        (["anthropic"], True, True, "ollama", "anthropic,rag"),
        (["ollama"], False, True, "ollama", "ollama,rag"),
        (["llamacpp", "openai"], False, True, "openai", "llamacpp,openai,rag"),
    ],
)
def test_rag_is_offered_the_model_the_stack_can_embed_with(
    providers: list[str], inference: bool, out: bool, embeds_with: str, options: str
) -> None:
    ui = Answers(
        "ai",
        *(["inference"] if inference else []),
        configure_ai=("memory", "pydantic-ai", providers, True, False),
        choose_rag_embedding=out,
    )
    assert select(ui).services == [f"ai[memory,pydantic-ai,{options}]"]
    assert ("choose_rag_embedding", embeds_with) in ui.choices


def test_where_ollama_runs_is_asked_once() -> None:
    """Answered at the inference step, the AI's own question is not asked."""
    set_ollama_mode_selection("ai", "docker")
    asked: list[str] = []

    def answer(prompt: str, default: bool = True) -> bool:
        asked.append(prompt)
        return t("interactive.ai_provider.ollama") in prompt

    with patch("typer.confirm", side_effect=answer):
        interactive_ai_service_config("ai")
    assert any(t("interactive.ai_provider.ollama") in prompt for prompt in asked)
    assert not any(t("interactive.ai_ollama_host_prompt") in p for p in asked)


def test_a_rerun_forgets_a_placement_it_no_longer_chose() -> None:
    """Guided setup goes back by running the steps again."""
    set_ollama_mode_selection("ai", "docker")
    select(Answers())
    assert get_ollama_mode_selection("ai") == "none"


def test_each_question_names_the_part_then_says_what_it_is() -> None:
    ui = Answers()
    select(ui)
    for spec in [*SERVICES.values(), COMPONENTS["scheduler"]]:
        question = f"Add {spec.display_title}? {spec.description}"
        assert question in ui.questions[spec.name]
