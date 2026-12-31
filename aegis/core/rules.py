"""The rules between the parts of a selection, as data: what ``init``
refuses and what a choice brings with it, each said in a sentence an agent
can read before the selection is made. ``aegis menu`` carries them.

A rule here enforces nothing: the checks do, and
``tests/core/test_menu_rules.py`` holds each rule to them. Its example is
a selection ``init`` refuses, or one that brings what it says, and a check
or a bringing option with no rule here fails.
"""

from dataclasses import dataclass
from typing import Any

from .selection import NAME_LENGTH, RESERVED_NAMES


@dataclass(frozen=True)
class Rule:
    name: str
    # The options it reads, as ``part.option`` (or a flag of ``init``).
    reads: tuple[str, ...]
    says: str
    # A selection that shows it, as ``aegis menu`` takes one.
    example: dict[str, str]
    # The component the example brings; empty: ``init`` refuses it.
    brings: str = ""


RULES: tuple[Rule, ...] = (
    Rule(
        name="project-name",
        reads=("name",),
        says=(
            "A project name is letters, digits, hyphens and underscores, at "
            f"most {NAME_LENGTH} characters, and not "
            f"{' or '.join(RESERVED_NAMES)}."
        ),
        example={"name": "aegis", "services": "auth"},
    ),
    Rule(
        name="python-version",
        reads=("python_version",),
        says="The Python version is one the menu lists.",
        example={"services": "auth", "python_version": "2.7"},
    ),
    Rule(
        name="blueprint",
        reads=("blueprint",),
        says=(
            "A blueprint is one the menu lists. It stands for its selection, "
            "and components or services named beside it replace its own."
        ),
        example={"blueprint": "nope"},
    ),
    Rule(
        name="required-components",
        reads=("components", "services"),
        says=(
            "With components named outright, every component a service "
            "requires is among them (a part's requires says which). Leave "
            "components out and the services bring theirs."
        ),
        example={"components": "redis", "services": "auth"},
    ),
    Rule(
        name="scheduler-database-engine",
        reads=("scheduler.backend", "database.engine"),
        says=(
            "A persistent scheduler keeps its jobs in the stack's database, "
            "so the two engines match (neon is postgres)."
        ),
        example={"components": "scheduler[postgres],database[sqlite]"},
    ),
    Rule(
        name="ai-database-engine",
        reads=("ai.backend", "database.engine"),
        says=(
            "A persistent AI backend (sqlite or postgres) keeps its rows in "
            "the stack's one database, so the two engines match (neon is "
            "postgres)."
        ),
        example={"components": "database[postgres]", "services": "ai[sqlite]"},
    ),
    Rule(
        name="local-provider-engine",
        reads=("ai.providers", "inference.engine"),
        says=(
            "An inference component named beside a local AI provider "
            "(ollama, llamacpp, splash) runs that provider's engine: one local "
            "provider, not no_chat, not the other engine. Leave inference "
            "out and the provider brings it."
        ),
        example={"components": "inference[llamacpp]", "services": "ai[ollama]"},
    ),
    Rule(
        name="inference-runs-something",
        reads=(
            "inference.engine",
            "inference.speech",
            "inference.hearing",
            "inference.embeddings",
        ),
        says=(
            "An inference component with no chat model server (no_chat) runs "
            "another: embeddings, a speech server (kokoro_fastapi) or a "
            "hearing server (speaches). With none it runs nothing, so add one "
            "or leave inference out."
        ),
        example={"components": "inference[no_chat]"},
    ),
    Rule(
        name="rag-embedder",
        reads=(
            "ai.rag",
            "ai.embed_server",
            "ai.providers",
            "inference.engine",
            "inference.embeddings",
        ),
        says=(
            "RAG told to embed through a server (embed_server) needs one in "
            "the stack: the inference component's embeddings server, Ollama, "
            "or OpenAI among the providers."
        ),
        example={
            "components": "inference[no_chat,kokoro_fastapi]",
            "services": "ai[anthropic,rag,embed_server]",
        },
    ),
    Rule(
        name="rag-embed-place",
        reads=("ai.embed_server", "ai.embed_in_process"),
        says="RAG embeds through a server or in the app: one of the two, not both.",
        example={"services": "ai[rag,embed_server,embed_in_process]"},
    ),
    Rule(
        name="insights-per-user",
        reads=("insights.per_user", "auth.level"),
        says=(
            "Per-user insights keeps a project per user and organization, "
            "so it needs the auth service at its org level beside it."
        ),
        example={"services": "insights[per_user],auth"},
    ),
    Rule(
        name="evals-harness",
        reads=("ai.evals", "ai.framework", "ai.backend"),
        says=(
            "The eval harness scores Pydantic AI's tool events and keeps its "
            "runs as rows, so it needs the pydantic-ai framework and a "
            "database backend (sqlite or postgres), not memory."
        ),
        example={"services": "ai[langchain,sqlite,evals]"},
    ),
    Rule(
        name="auth-database",
        reads=("auth.engine",),
        says="An auth database engine named in the brackets brings that database.",
        example={"services": "auth[postgres]"},
        brings="database[postgres]",
    ),
    Rule(
        name="ai-storage-database",
        reads=("ai.backend",),
        says=(
            "AI conversation storage in sqlite or postgres brings the "
            "database of that engine; memory brings none."
        ),
        example={"services": "ai[sqlite]"},
        brings="database[sqlite]",
    ),
    Rule(
        name="scheduler-database",
        reads=("scheduler.backend",),
        says=(
            "A persistent scheduler (sqlite or postgres) brings the database "
            "of that engine; memory brings none."
        ),
        example={"components": "scheduler[sqlite]"},
        brings="database[sqlite]",
    ),
    Rule(
        name="ai-inference",
        reads=("ai.providers", "ai.rag", "ai.embed_in_process"),
        says=(
            "A local AI provider brings the inference component with its "
            "engine. RAG with no embedding model to call (no OpenAI among the "
            "providers, and Ollama not the engine) brings the component's "
            "embeddings server, with no chat model server beside a hosted "
            "provider; embed_in_process keeps the model in the app and "
            "brings nothing."
        ),
        example={"services": "ai[anthropic,rag]"},
        brings="inference[no_chat,embeddings]",
    ),
)


def listed() -> list[dict[str, Any]]:
    """The rules as the menu carries them."""
    return [
        {
            "name": rule.name,
            "kind": "brings" if rule.brings else "refuses",
            "reads": list(rule.reads),
            "says": rule.says,
            "example": dict(rule.example),
            **({"brings": rule.brings} if rule.brings else {}),
        }
        for rule in RULES
    ]
