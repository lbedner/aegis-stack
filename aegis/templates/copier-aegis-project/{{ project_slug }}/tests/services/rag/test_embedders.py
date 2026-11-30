"""Who embeds (``rag.embedders``): a model server asked over HTTP, with no
embedding library in the app; and whether it is there to ask."""

import json
from typing import Any

import httpx
import pytest

from app.services.rag import embedders
from app.services.rag.embedders import Embedder, EmbedderError

OLLAMA = Embedder(
    provider=embedders.OLLAMA, model="nomic-embed-text", url="http://ollama:11434"
)


class _Server:
    """An embedding server: each text's vector is its length, handed back
    out of order, as a server may; ``asked`` is every request it got."""

    def __init__(self, models: tuple[str, ...] = ("nomic-embed-text:latest",)) -> None:
        self.models = models
        self.asked: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        sent = json.loads(request.content)
        if not any(m.split(":")[0] == sent["model"] for m in self.models):
            return httpx.Response(404, json={"error": "model not found, try pulling"})
        data: list[dict[str, Any]] = [
            {"index": n, "embedding": [float(len(text))]}
            for n, text in enumerate(sent["input"])
        ]
        return httpx.Response(200, json={"data": data[::-1]})


def _down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


def test_a_model_server_embeds_each_text_in_the_order_given() -> None:
    server = _Server()
    embed = embedders.build(OLLAMA, transport=httpx.MockTransport(server))
    assert embed(["a", "bbb", "cc"]) == [[1.0], [3.0], [2.0]]
    asked = server.asked[0]
    assert str(asked.url) == "http://ollama:11434/v1/embeddings"
    assert json.loads(asked.content)["model"] == "nomic-embed-text"


def test_many_texts_go_a_request_at_a_time() -> None:
    server = _Server()
    embed = embedders.build(OLLAMA, transport=httpx.MockTransport(server))
    texts = ["x" * (n % 7) for n in range(embedders.TEXTS * 2 + 1)]
    assert embed(texts) == [[float(len(t))] for t in texts]
    assert len(server.asked) == 3


def test_openai_is_asked_with_its_key() -> None:
    server = _Server(("text-embedding-3-small",))
    openai = Embedder(provider=embedders.OPENAI, model="text-embedding-3-small")
    embed = embedders.build(openai, key="sk-x", transport=httpx.MockTransport(server))
    assert embed(["ab"]) == [[2.0]]
    assert server.asked[0].url.host == "api.openai.com"
    assert server.asked[0].headers["authorization"] == "Bearer sk-x"


def test_openai_without_a_key_says_so() -> None:
    openai = Embedder(provider=embedders.OPENAI, model="text-embedding-3-small")
    with pytest.raises(EmbedderError, match="OPENAI_API_KEY"):
        embedders.build(openai)


def test_a_model_the_server_lacks_says_what_the_server_said() -> None:
    server = _Server(models=("llama3.1:8b",))
    embed = embedders.build(OLLAMA, transport=httpx.MockTransport(server))
    with pytest.raises(EmbedderError, match="try pulling"):
        embed(["a"])


def test_a_server_that_is_down_names_itself() -> None:
    embed = embedders.build(OLLAMA, transport=httpx.MockTransport(_down))
    with pytest.raises(EmbedderError, match="http://ollama:11434"):
        embed(["a"])


def test_each_provider_has_a_model_when_none_is_named() -> None:
    assert Embedder.of(embedders.OLLAMA, None).model == "nomic-embed-text"
    assert Embedder.of(embedders.OPENAI, None).model == "text-embedding-3-small"
    assert Embedder.of(embedders.OPENAI, "mine").name == "openai:mine"


@pytest.mark.asyncio
async def test_a_model_server_is_ready_when_it_holds_the_model() -> None:
    held = httpx.MockTransport(_Server())
    lacking = httpx.MockTransport(_Server(models=("llama3.1:8b",)))
    assert await embedders.problem(OLLAMA, transport=held) is None
    assert "ollama pull nomic-embed-text" in (
        await embedders.problem(OLLAMA, transport=lacking) or ""
    )
    assert "did not answer" in (
        await embedders.problem(OLLAMA, transport=httpx.MockTransport(_down)) or ""
    )


@pytest.mark.asyncio
async def test_openai_is_ready_with_a_key_and_nothing_asked() -> None:
    openai = Embedder(provider=embedders.OPENAI, model="text-embedding-3-small")
    assert await embedders.problem(openai, key="sk-x") is None
    assert "OPENAI_API_KEY" in (await embedders.problem(openai) or "")


def test_openais_key_goes_to_no_other_server() -> None:
    """Ollama, or a server at RAG_EMBEDDING_URL, is never handed it."""
    from app.core.config import Settings
    from app.services.rag.config import RAGServiceConfig

    def key(**set_to: str) -> str | None:
        settings = Settings(OPENAI_API_KEY="sk-openai", **set_to)  # type: ignore[arg-type]
        return RAGServiceConfig.from_settings(settings).embedding_key

    assert key(RAG_EMBEDDING_PROVIDER="openai") == "sk-openai"
    assert key(RAG_EMBEDDING_PROVIDER="ollama") is None
    assert key(RAG_EMBEDDING_PROVIDER="ollama", OLLAMA_API_KEY="o") == "o"
    assert key(RAG_EMBEDDING_PROVIDER="openai", RAG_EMBEDDING_URL="http://x") is None


@pytest.mark.asyncio
async def test_a_bare_model_name_is_its_latest_tag_and_no_other() -> None:
    other = httpx.MockTransport(_Server(models=("nomic-embed-text:v1.5",)))
    assert "ollama pull" in (await embedders.problem(OLLAMA, transport=other) or "")
