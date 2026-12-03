"""What ``remove-service`` leaves behind: a component the service brought
that nothing left in the stack uses is named, with the command that
removes it; nothing is removed on a guess."""

import pytest

from aegis.commands.remove import dependency_candidates, unused_after
from aegis.core.option_spec import installed_delta, options_in
from aegis.core.services import SERVICES

AI = {"include_ai": True, "ai_providers": "anthropic", "ai_backend": "memory"}
RAG = {"ai_rag": True, "ai_rag_embed_server": True}
EMBEDS = {"include_inference": True, "inference_embeddings": "embeddings"}
OLLAMA = {"ai_providers": "ollama", "include_inference": True}
STORED = {"ai_backend": "sqlite", "include_database": True}
AUTH = {"include_auth": True, "include_database": True}
KEPT_JOBS = {"include_scheduler": True, "scheduler_backend": "sqlite"}
IN_APP = {"ai_rag": True, "ai_rag_embed_server": False}
OWN_ENGINE = {"include_inference": True, "inference_engine": "llamacpp"}
MEETINGS = {
    "include_meetings": True,
    "include_browser": True,
    "include_runner": True,
    "include_database": True,
}


def test_a_services_options_are_read_as_the_project_holds_them() -> None:
    """The same shape its brackets parse to, so what they bring can be
    asked of an installed service."""
    held = options_in(SERVICES["ai"], AI | RAG | {"ai_providers": "anthropic,openai"})
    assert held["providers"] == ["anthropic", "openai"]
    assert held["backend"] == "memory"
    assert held["rag"] is True


@pytest.mark.parametrize(
    ("answers", "removing", "unused"),
    [
        (AI | RAG | EMBEDS, ["ai"], ["inference"]),
        (AI | OLLAMA, ["ai"], ["inference"]),
        (AI, ["ai"], []),
        (AI | STORED, ["ai"], ["database"]),
        (AI | STORED | AUTH, ["ai"], []),
        (AI | STORED | AUTH, ["ai", "auth"], ["database"]),
        (AI | OLLAMA | AUTH, ["auth"], ["database"]),
        (AI | STORED | KEPT_JOBS, ["ai"], []),
        (AI | IN_APP | OWN_ENGINE, ["ai"], []),
        (MEETINGS, ["meetings"], ["browser", "database", "runner"]),
    ],
    ids=[
        "embeddings-server",
        "ollama",
        "nothing-brought",
        "its-database",
        "database-auth-still-uses",
        "both-users-removed",
        "another-services-inference-stays",
        "database-the-scheduler-keeps-jobs-in",
        "inference-rag-in-the-app-never-used",
        "what-an-unused-component-needed-too",
    ],
)
def test_what_a_removed_service_brought_and_nothing_else_uses(
    answers: dict[str, object], removing: list[str], unused: list[str]
) -> None:
    assert unused_after(removing, dict(answers), dependency_candidates()) == unused


def test_a_flag_an_old_answers_file_has_on_is_not_asked_for_again() -> None:
    """``"yes"`` is on to every reader of a flag, so a request for it
    changes nothing."""
    assert installed_delta("ai[rag]", SERVICES["ai"], AI | {"ai_rag": "yes"}) == {}
