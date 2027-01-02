"""Tests for chunking-strategy presets and agent-scoped search."""

from typing import Any

import pytest

from app.services.rag.chunking import CHUNKING_STRATEGIES, chunk_params_for_strategy
from app.services.rag.models import SearchResult
from app.services.rag.service import RAGService, SearchError
from app.services.rag.vectorstore import EmbedderChangedError


def test_every_strategy_moves_on_by_more_than_it_repeats() -> None:
    """Public: ``knowledge_base_source.chunking_strategy`` holds its name.
    One that is gone reads as a paragraph's, so an old row still indexes."""
    assert set(CHUNKING_STRATEGIES) == {"paragraph", "sentence", "fixed", "code"}
    for name, (size, overlap) in CHUNKING_STRATEGIES.items():
        assert size > overlap >= 0
        assert chunk_params_for_strategy(name) == (size, overlap)
    gone = chunk_params_for_strategy("nonsense")
    assert gone == CHUNKING_STRATEGIES["paragraph"]


def _result(source: str, score: float) -> SearchResult:
    return SearchResult(
        content=f"chunk from {source}",
        metadata={"source": source},
        score=score,
        rank=1,
    )


class MockSettings:
    """Minimal settings for RAGService construction."""

    RAG_ENABLED = True
    RAG_PERSIST_DIRECTORY = "./test_data/chromadb"
    RAG_EMBEDDING_PROVIDER = "sentence-transformers"
    RAG_EMBEDDING_MODEL = "all-MiniLM-L6-v2"
    RAG_MODEL_CACHE_DIR = "./test_data/models"
    RAG_EMBEDDING_URL = None
    OPENAI_API_KEY = None
    RAG_CHUNK_SIZE = 500
    RAG_CHUNK_OVERLAP = 100
    RAG_DEFAULT_TOP_K = 3
    RAG_RERANK_MODEL = ""


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> RAGService:
    from app.services.rag.config import get_rag_config

    rag_service = RAGService(get_rag_config(MockSettings()))

    per_collection: dict[str, list[SearchResult]] = {
        "kb-food": [_result("food.md", 0.9), _result("food2.md", 0.5)],
        "kb-health": [_result("health.md", 0.7)],
    }

    async def fake_search(
        query: str,
        collection_name: str,
        top_k: int | None = None,
        filter_metadata: dict[str, Any] | None = None,
        vector: list[float] | None = None,
    ) -> list[SearchResult]:
        assert vector == [1.0]  # the question, embedded once for them all
        if collection_name == "kb-stale":
            raise EmbedderChangedError(collection_name, "one-model", "another")
        if collection_name not in per_collection:
            raise SearchError(f"no such collection: {collection_name}")
        return per_collection[collection_name]

    async def question(query: str) -> list[float]:
        return [1.0]

    monkeypatch.setattr(rag_service.vectorstore, "question", question)
    monkeypatch.setattr(rag_service, "search", fake_search)
    return rag_service


@pytest.mark.parametrize(
    ("allowed", "top_k", "found"),
    [
        # Theirs together, the best first, cut to ``top_k``.
        (["kb-food", "kb-health"], 2, ["food.md", "health.md"]),
        (["kb-health"], 5, ["health.md"]),
        # One that is missing, or another model embedded, is passed over.
        (["kb-ghost", "kb-health"], 5, ["health.md"]),
        (["kb-stale", "kb-health"], 5, ["health.md"]),
    ],
)
async def test_a_scoped_search_is_of_the_collections_allowed(
    service: RAGService, allowed: list[str], top_k: int, found: list[str]
) -> None:
    results = await service.search_scoped(
        "query", allowed_collections=allowed, top_k=top_k
    )

    assert [r.metadata["source"] for r in results] == found


async def test_an_agent_is_told_why_nothing_was_searched(
    service: RAGService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A collection another model embedded is skipped by the search: the
    ``knowledge`` tool says so, where it once came back empty."""
    from types import SimpleNamespace

    from app.services.ai.domains.chat import knowledge as tool
    from app.services.rag import collections

    async def agent(slug: str) -> SimpleNamespace:
        return SimpleNamespace(knowledge_base_ids=("kb-missing",))

    async def issues(collections: tuple[str, ...]) -> list[str]:
        return [f"Reindex {collections[0]} to search or add to it."]

    monkeypatch.setattr(tool, "resolve_agent", agent)
    monkeypatch.setattr(collections, "get_rag_service", lambda: service)
    monkeypatch.setattr(collections, "issues", issues)

    said = await tool.knowledge("anything")

    assert said.passages == [] and "Reindex kb-missing" in (said.note or "")


@pytest.mark.parametrize(
    ("searching", "checking", "why"),
    [
        (SearchError("Failed to search: embedder down"), None, "embedder down"),
        (None, RuntimeError("store locked"), "store locked"),
    ],
)
async def test_what_fails_is_why_nothing_was_found(
    monkeypatch: pytest.MonkeyPatch,
    searching: Exception | None,
    checking: Exception | None,
    why: str,
) -> None:
    """The search failing, or the look at what is wrong failing after it:
    either is said, neither raised."""
    from types import SimpleNamespace

    from app.services.rag import collections

    async def search(*args: Any, **kwargs: Any) -> list[SearchResult]:
        if searching:
            raise searching
        return []

    async def issues(names: list[str]) -> list[str]:
        if checking:
            raise checking
        return []

    monkeypatch.setattr(
        collections, "get_rag_service", lambda: SimpleNamespace(search_scoped=search)
    )
    monkeypatch.setattr(collections, "issues", issues)

    found, said = await collections.search_or_why("anything", ["kb"])

    assert found == [] and why in (said or "")


class TestSearchFailing:
    """A refusal reaches the caller as it is, to be said; anything else
    is a ``SearchError``."""

    @pytest.mark.parametrize(
        ("raised", "seen"),
        [
            (EmbedderChangedError("code", "one-model", "another"), ValueError),
            (RuntimeError("the store is down"), SearchError),
        ],
        ids=["refused", "failed"],
    )
    async def test_a_search_that_cannot_be_made(
        self, monkeypatch: pytest.MonkeyPatch, raised: Exception, seen: type
    ) -> None:
        from app.services.rag.config import get_rag_config

        rag = RAGService(get_rag_config(MockSettings()))

        async def search(*args: Any, **kwargs: Any) -> list[SearchResult]:
            raise raised

        monkeypatch.setattr(rag.vectorstore, "search", search)

        with pytest.raises(seen, match=str(raised)):
            await rag.search("query", "code")
