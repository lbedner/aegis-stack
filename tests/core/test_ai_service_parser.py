"""``ai[framework, backend, providers..., features...]``: what each request
means, in any order, and which are refused."""

from typing import Any

import pytest

from aegis.core.ai_service_parser import (
    AIServiceConfig,
    ai_delta,
    is_ai_service_with_options,
    parse_ai_service_config,
)
from aegis.core.option_spec import VariantConflictError

LANGCHAIN = {"framework": "langchain"}
SQLITE = {"backend": "sqlite"}
BOTH = LANGCHAIN | SQLITE
EVERY_PROVIDER = ["openai", "anthropic", "google", "groq", "mistral", "cohere"]


def _config(**said: Any) -> AIServiceConfig:
    """What a bare ``ai`` is, with what the request says."""
    plain: dict[str, Any] = {
        "framework": "pydantic-ai",
        "backend": "memory",
        "providers": ["public"],
    }
    return AIServiceConfig(**plain | said)


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        ("ai", {}),
        ("ai[]", {}),
        ("ai[pydantic-ai]", {}),
        ("ai[memory]", {}),
        ("ai[public]", {}),
        ("ai[langchain]", LANGCHAIN),
        ("ai[sqlite]", SQLITE),
        ("ai[langchain, sqlite]", BOTH),
        *((f"ai[{name}]", {"providers": [name]}) for name in EVERY_PROVIDER),
        # Providers stay in the order they were named.
        (f"ai[{', '.join(EVERY_PROVIDER)}]", {"providers": EVERY_PROVIDER}),
        (
            "ai[google, anthropic, openai]",
            {"providers": ["google", "anthropic", "openai"]},
        ),
        ("ai[sqlite, groq, google]", SQLITE | {"providers": ["groq", "google"]}),
        # The rest in any order.
        ("ai[langchain, sqlite, groq]", BOTH | {"providers": ["groq"]}),
        ("ai[groq, sqlite, langchain]", BOTH | {"providers": ["groq"]}),
        (
            "ai[groq, pydantic-ai, sqlite, google]",
            SQLITE | {"providers": ["groq", "google"]},
        ),
        # With any space, or none.
        ("ai[langchain,sqlite]", BOTH),
        ("ai[  langchain  ,  sqlite  ]", BOTH),
        ("ai[langchain\t,\tsqlite]", BOTH),
        ("  ai[langchain]  ", LANGCHAIN),
        # A feature is on only when named, beside anything else.
        ("ai[voice]", {"voice_enabled": True}),
        ("ai[rag]", {"rag_enabled": True}),
        ("ai[voice, sqlite]", SQLITE | {"voice_enabled": True}),
        (
            "ai[langchain, sqlite, openai, rag, voice]",
            BOTH
            | {"providers": ["openai"], "rag_enabled": True, "voice_enabled": True},
        ),
        (
            "ai[sqlite, rag, evals]",
            SQLITE | {"rag_enabled": True, "evals_enabled": True},
        ),
        (
            "ai[sqlite, rag, embed_server]",
            SQLITE | {"rag_enabled": True, "embed_server": True},
        ),
        (
            "ai[sqlite, rag, embed_in_process]",
            SQLITE | {"rag_enabled": True, "embed_in_process": True},
        ),
    ],
)
def test_what_is_asked_for(asked: str, said: dict[str, Any]) -> None:
    assert parse_ai_service_config(asked) == _config(**said)


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ("ai[invalid]", "Unknown value 'invalid'"),
        ("ai[langchain, pydantic-ai]", "framework"),
        ("ai[memory, sqlite]", "backend"),
        ("auth[sqlite]", "Expected 'ai'"),
        ("not_a_service", "Expected 'ai'"),
        ("ai[langchain", "Malformed brackets"),
        ("ai[rag, embed_server, embed_in_process]", "embed_"),
    ],
)
def test_what_is_refused(asked: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_ai_service_config(asked)


@pytest.mark.parametrize(
    ("asked", "has"),
    [
        # Plain: the backend is still chosen from the stack's components.
        ("ai", False),
        ("  ai  ", False),
        ("auth", False),
        ("ai_test", False),
        ("my_ai", False),
        ("ai[]", True),
        ("ai[langchain, sqlite, openai]", True),
        ("  ai[sqlite]  ", True),
    ],
)
def test_whether_it_names_options(asked: str, has: bool) -> None:
    assert is_ai_service_with_options(asked) is has


class TestRagAddedLaterEmbedsWhereANewOneWould:
    """``embed_default``: RAG turned on by ``add-service`` takes the
    default a new stack's would, unless the request says."""

    @staticmethod
    def _added(service: str, **answers: object) -> dict[str, bool]:
        from aegis.core.ai_service_parser import embed_default
        from aegis.core.option_spec import variant_answers
        from aegis.core.services import SERVICES

        changes = variant_answers(service, SERVICES["ai"])
        return embed_default(service, changes, answers)

    def test_by_its_chat_provider(self) -> None:
        out = {"ai_rag_embed_server": True}
        assert self._added("ai[rag]", ai_providers="openai,anthropic") == out
        assert self._added("ai[rag, openai]", ai_providers="public") == out
        assert self._added("ai[rag]", ai_providers="ollama") == out
        # A provider that embeds nothing has RAG bring the embeddings server.
        assert self._added("ai[rag]", ai_providers="anthropic") == out

    def test_an_upgrade_brings_the_server_for_the_providers_it_will_have(self) -> None:
        """``ai[rag]`` names no provider: the project's own decide, with
        any the request adds."""
        from aegis.core.ai_service_parser import upgrade_inference

        has = {"include_ai": True}
        server = ["inference[no_chat,embeddings]"]
        rag = {"ai_rag": True}
        assert (
            upgrade_inference("ai[rag]", rag, has | {"ai_providers": "anthropic"})
            == server
        )
        assert upgrade_inference("ai[rag]", rag, has | {"ai_providers": "openai"}) == []
        asked = "ai[rag,embed_in_process]"
        assert upgrade_inference(asked, rag, has | {"ai_providers": "anthropic"}) == []
        named = {"ai_providers": "anthropic,ollama"}
        assert upgrade_inference(
            "ai[ollama]", named, has | {"ai_providers": "anthropic"}
        ) == ["inference"]
        assert (
            upgrade_inference(
                "ai[voice]",
                {"ai_voice": True},
                has | {"ai_providers": "anthropic", "ai_rag": True},
            )
            == []
        )

    def test_rag_moved_out_of_the_app_brings_the_server_too(self) -> None:
        from aegis.core.ai_service_parser import upgrade_inference

        in_app = {"include_ai": True, "ai_providers": "anthropic", "ai_rag": True}
        out = {"ai_rag_embed_server": True}
        assert upgrade_inference("ai[embed_server]", out, in_app) == [
            "inference[no_chat,embeddings]"
        ]

    def test_a_removed_service_leaves_no_capability_on(self) -> None:
        """So ``add-service ai`` after ``remove-service ai`` is the service
        asked for, not the RAG the removed one had."""
        from aegis.core.services import SERVICES

        assert SERVICES["ai"].reset_answers_on_remove == {
            "ai_rag": False,
            "ai_rag_embed_server": False,
            "ai_voice": False,
            "ai_evals": False,
        }

    def test_by_the_stacks_own_server(self) -> None:
        """As a new stack with the same component would
        (``inference_embeds``)."""
        out = {"ai_rag_embed_server": True}
        served = {"include_inference": True, "inference_embeddings": "embeddings"}
        assert self._added("ai[rag]", ai_providers="anthropic", **served) == out
        ollama = {"include_inference": True, "inference_engine": "ollama"}
        assert self._added("ai[rag]", ai_providers="anthropic", **ollama) == out
        llama = {"include_inference": True, "inference_engine": "llamacpp"}
        assert self._added("ai[rag]", ai_providers="anthropic", **llama) == {
            "ai_rag_embed_server": False
        }

    def test_not_when_the_request_says_or_rag_was_there(self) -> None:
        in_app = {"ai_rag_embed_server": False}
        asked = "ai[rag, embed_in_process]"
        assert self._added(asked, ai_providers="openai") == in_app
        has = {"include_ai": True, "ai_rag": True, "ai_providers": "openai"}
        assert self._added("ai[rag]", **has) == {}
        assert self._added("ai[voice]", ai_providers="openai") == {}

    def test_an_answer_a_removed_ai_left_is_not_kept(self) -> None:
        """Removing the service leaves its answers behind."""
        left = {"include_ai": False, "ai_rag": True, "ai_rag_embed_server": False}
        assert self._added("ai[rag, openai]", **left) == {"ai_rag_embed_server": True}

    def test_in_process_is_refused_where_a_server_embeds(self) -> None:
        """Nothing in add-service puts the model back, so it says so and
        does not report the request as already met."""
        from aegis.core.option_spec import VariantConflictError

        has = {"include_ai": True, "ai_rag": True, "ai_rag_embed_server": True}
        with pytest.raises(VariantConflictError, match="does not move it back"):
            self._added("ai[embed_in_process]", **has)
        assert (
            self._added("ai[embed_in_process]", **has | {"ai_rag_embed_server": False})
            == {}
        )


class TestEvalsAddedLaterAreCheckedAgainstTheProject:
    """``ai_delta`` reads the project's answers beside the request."""

    ANSWERS = {"include_ai": True, "ai_backend": "sqlite", "ai_evals": False}

    def test_a_langchain_project_is_refused(self) -> None:
        answers = {**self.ANSWERS, "ai_framework": "langchain"}

        with pytest.raises(VariantConflictError, match="Pydantic AI"):
            ai_delta("ai[sqlite,evals]", {"ai_evals": True}, answers)

    def test_a_pydantic_ai_project_with_a_database_is_not(self) -> None:
        answers = {**self.ANSWERS, "ai_framework": "pydantic-ai"}

        assert ai_delta("ai[evals]", {"ai_evals": True}, answers)["ai_evals"] is True
