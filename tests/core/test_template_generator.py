"""What ``TemplateGenerator`` answers a project's templates with, for the
components and services asked for."""

import pytest
import yaml

from aegis.cli.interactive import set_auth_level_selection
from aegis.constants import AnswerKeys
from aegis.core.component_files import get_template_path
from aegis.core.components import COMPONENTS
from aegis.core.service_resolver import ServiceResolver
from aegis.core.services import SERVICES
from aegis.core.template_generator import TemplateGenerator
from aegis.i18n import t


def _answers(components: list[str], services: list[str]) -> dict[str, str]:
    generator = TemplateGenerator("test", components, selected_services=services)
    return generator.get_template_context()


@pytest.mark.parametrize(
    ("components", "services", "answers"),
    [
        (
            [],
            [],
            {
                "include_ai": "no",
                "include_auth": "no",
                "include_blog": "no",
                "include_comms": "no",
                "include_insights": "no",
                "ai_backend": "memory",
                "ai_voice": "no",
                "auth_level": "basic",
                "include_oauth": "no",
            },
        ),
        (
            ["database"],
            ["comms", "auth", "ai", "blog"],
            {
                "include_ai": "yes",
                "include_auth": "yes",
                "include_blog": "yes",
                "include_comms": "yes",
                "ai_backend": "sqlite",
            },
        ),
        ([], ["comms"], {"include_comms": "yes", "include_auth": "no"}),
        (["database"], ["blog"], {"include_blog": "yes", "include_ai": "no"}),
        # Neon is Postgres on another host: the engine is the same, so all
        # that is written for Postgres is used as it is.
        (
            ["database"],
            [],
            {
                "database_engine": "sqlite",
                "postgres_provider": "container",
                "ai_backend": "memory",
            },
        ),
        (
            ["database[postgres]"],
            [],
            {"database_engine": "postgres", "postgres_provider": "container"},
        ),
        (
            ["database[neon]"],
            [],
            {"database_engine": "postgres", "postgres_provider": "neon"},
        ),
        (["database[neon]"], ["ai"], {"database_engine": "postgres"}),
        # AI keeps its conversations where there is a database, unless told.
        (
            [],
            ["ai"],
            {
                "ai_backend": "memory",
                "ai_with_persistence": "no",
                "ai_rag": "no",
                "ai_voice": "no",
                "ai_evals": "no",
            },
        ),
        (
            ["database"],
            ["ai"],
            {"ai_backend": "sqlite", "ai_with_persistence": "yes"},
        ),
        (["database[sqlite]"], ["ai"], {"ai_backend": "sqlite"}),
        (["database"], ["ai[memory]"], {"ai_backend": "memory"}),
        ([], ["ai[sqlite]"], {"ai_backend": "sqlite"}),
        ([], ["ai[voice]"], {"ai_voice": "yes", "ai_rag": "no"}),
        ([], ["ai[rag]"], {"ai_voice": "no", "ai_rag": "yes"}),
        ([], ["ai[rag, voice]"], {"ai_voice": "yes", "ai_rag": "yes"}),
        (
            ["database"],
            ["ai[sqlite, rag, voice]"],
            {"ai_backend": "sqlite", "ai_voice": "yes", "ai_rag": "yes"},
        ),
        (["database"], ["ai[sqlite, evals]"], {"ai_evals": "yes"}),
        # Whoever builds the generator, not only an ``aegis init`` that also
        # set the prompt's choice.
        (
            ["database"],
            ["ai[sqlite, langchain, openai]"],
            {"ai_framework": "langchain"},
        ),
        (
            [],
            ["auth"],
            {"auth_level": "basic", "include_auth_rbac": "no", "include_oauth": "no"},
        ),
        ([], ["auth[]"], {"auth_level": "basic", "include_auth_rbac": "no"}),
        ([], ["auth[basic]"], {"auth_level": "basic", "include_oauth": "no"}),
        ([], ["auth[rbac]"], {"auth_level": "rbac", "include_auth_rbac": "yes"}),
        (
            ["database"],
            ["auth[rbac]", "ai"],
            {"auth_level": "rbac", "include_auth_rbac": "yes", "include_ai": "yes"},
        ),
        # An organization has roles.
        (
            [],
            ["auth[org]"],
            {
                "auth_level": "org",
                "include_auth_org": "yes",
                "include_auth_rbac": "yes",
            },
        ),
        # OAuth goes with any level and brings none, in any order.
        (
            [],
            ["auth[oauth]"],
            {"auth_level": "basic", "include_auth_rbac": "no", "include_oauth": "yes"},
        ),
        (
            [],
            ["auth[rbac,oauth]"],
            {"auth_level": "rbac", "include_auth_rbac": "yes", "include_oauth": "yes"},
        ),
        (
            [],
            ["auth[oauth,rbac]"],
            {"auth_level": "rbac", "include_auth_rbac": "yes", "include_oauth": "yes"},
        ),
        (
            [],
            ["auth[org,oauth]"],
            {
                "auth_level": "org",
                "include_auth_org": "yes",
                "include_auth_rbac": "yes",
                "include_oauth": "yes",
            },
        ),
        (
            ["database"],
            ["insights", "auth"],
            {
                "include_insights": "yes",
                "include_auth": "yes",
                "insights_github": "yes",
                "insights_pypi": "yes",
                "insights_plausible": "no",
                "insights_reddit": "no",
            },
        ),
        (
            [],
            ["insights[github,pypi,plausible,reddit]"],
            {
                "include_insights": "yes",
                "insights_github": "yes",
                "insights_pypi": "yes",
                "insights_plausible": "yes",
                "insights_reddit": "yes",
            },
        ),
        (
            [],
            ["insights[plausible]"],
            {
                "include_insights": "yes",
                "insights_github": "no",
                "insights_pypi": "no",
                "insights_plausible": "yes",
                "insights_reddit": "no",
            },
        ),
    ],
)
def test_what_is_answered(
    components: list[str], services: list[str], answers: dict[str, str]
) -> None:
    context = _answers(components, services)
    assert {key: context[key] for key in answers} == answers


@pytest.mark.parametrize(
    ("components", "service", "answer"),
    [
        # The default provider is hosted and embeds nothing.
        (["database"], "ai[sqlite, rag]", "yes"),
        (["database"], "ai[sqlite, rag, embed_server]", "yes"),
        # Ollama embeds; llama.cpp, as it is started, does not.
        (["database", "inference"], "ai[sqlite, rag]", "yes"),
        (["database", "inference[llamacpp]"], "ai[sqlite, rag]", "no"),
        # OpenAI embeds with the key it already has. Anthropic has no model
        # that does, so the embeddings server comes with it.
        (["database"], "ai[sqlite, openai, rag]", "yes"),
        (["database"], "ai[sqlite, anthropic, rag]", "yes"),
        # Whatever would embed, asking keeps the model in the app.
        (["database"], "ai[sqlite, rag, embed_in_process]", "no"),
        (["database"], "ai[sqlite, openai, rag, embed_in_process]", "no"),
        (["database", "inference"], "ai[sqlite, rag, embed_in_process]", "no"),
        # Without RAG there is nothing to embed.
        (["database", "inference"], "ai[sqlite]", "no"),
        (["database"], "ai[sqlite, embed_server]", "no"),
    ],
)
def test_whether_rag_embeds_out_of_the_app(
    components: list[str], service: str, answer: str
) -> None:
    """Out of the app's process, the stack ships without torch."""
    assert _answers(components, [service])["ai_rag_embed_server"] == answer


def test_rag_embeds_in_one_place() -> None:
    with pytest.raises(ValueError, match="embed_server or embed_in_process"):
        _answers(["database"], ["ai[rag, embed_server, embed_in_process]"])


def test_a_level_in_brackets_wins_over_the_prompts() -> None:
    set_auth_level_selection(service_name="auth", level="rbac")
    context = _answers([], ["auth[basic]"])
    assert (context["auth_level"], context["include_auth_rbac"]) == ("basic", "no")


@pytest.mark.parametrize(
    ("service", "errors"),
    [
        ("ai[sqlite, evals]", []),
        ("ai[postgres, evals]", []),
        # LangChain records no tool events to score.
        (
            "ai[langchain, sqlite, evals]",
            [t("validation.evals_needs_pydantic_ai", framework="langchain")],
        ),
        # Datasets and runs are rows.
        ("ai[evals]", [t("validation.evals_needs_database")]),
    ],
)
def test_what_evals_need(service: str, errors: list[str]) -> None:
    assert ServiceResolver.validate_services([service]) == errors


def test_a_project_keeps_its_answers() -> None:
    """One that is not saved is lost when a later add, remove or update
    renders the shared files again."""
    saved = get_template_path() / "{{ project_slug }}/.copier-answers.yml.jinja"
    kept = [AnswerKeys.include_key(name) for name in SERVICES] + [
        AnswerKeys.AUTH_LEVEL,
        AnswerKeys.AUTH_RBAC,
        AnswerKeys.AUTH_ORG,
        AnswerKeys.HTMX,
    ]
    lines = saved.read_text().splitlines()
    assert [key for key in kept if f"{key}: {{{{ {key} }}}}" not in lines] == []


def test_htmx_is_always_asked_for_and_off_by_default() -> None:
    """It is added beside Flet, never instead: no variant, no condition."""
    questions = get_template_path().parents[2] / "copier.yml"
    asked = yaml.safe_load(questions.read_text())[AnswerKeys.HTMX]
    assert asked == {"type": "bool", "default": False, "help": asked["help"]}


def test_template_files_entries_exist_in_template() -> None:
    """Every ``template_files`` preview path must resolve in the template tree,
    with entries ending in ``/`` pointing at a directory."""
    root = get_template_path() / "{{ project_slug }}"
    missing: list[tuple[str, str]] = []
    for name, spec in {**COMPONENTS, **SERVICES}.items():
        for entry in spec.template_files:
            is_dir_entry = entry.endswith("/")
            candidate = root / entry.rstrip("/")
            if is_dir_entry:
                if not candidate.is_dir():
                    missing.append((name, entry))
            elif not (
                candidate.exists()
                or candidate.with_name(f"{candidate.name}.jinja").exists()
            ):
                missing.append((name, entry))
    assert missing == []
