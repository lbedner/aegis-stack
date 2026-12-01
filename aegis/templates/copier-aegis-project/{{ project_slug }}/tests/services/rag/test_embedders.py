"""Who embeds (``rag.embedders``): a model server asked over HTTP, with no
embedding library in the app; and whether it is there to ask."""

import json
from typing import Any

import httpx
import pytest

from app.core.config import Settings
from app.services.rag import embedders
from app.services.rag.config import RAGServiceConfig
from app.services.rag.embedders import Embedder, EmbedderError

OLLAMA = Embedder(
    provider=embedders.OLLAMA, model="nomic-embed-text", url="http://ollama:11434"
)


LEAD = embedders.TASK_PREFIXES["nomic-embed-text"][0]


class _Server:
    """An embedding server: each text's vector is its length (less what
    leads a document for nomic-embed-text, ``LEAD``), handed back
    out of order, as a server may; ``asked`` is every request it got and
    ``sent`` every text."""

    def __init__(self, models: tuple[str, ...] = ("nomic-embed-text:latest",)) -> None:
        self.models = models
        self.asked: list[httpx.Request] = []
        self.sent: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": m} for m in self.models]})
        sent = json.loads(request.content)
        if not any(m.split(":")[0] == sent["model"] for m in self.models):
            return httpx.Response(404, json={"error": "model not found, try pulling"})
        self.sent += sent["input"]
        data: list[dict[str, Any]] = [
            {"index": n, "embedding": [float(len(text.removeprefix(LEAD)))]}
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


def test_a_model_trained_with_task_prefixes_is_sent_them() -> None:
    """A document and a question each lead with their own
    (``TASK_PREFIXES``)."""
    server = _Server()
    embed = embedders.build(OLLAMA, transport=httpx.MockTransport(server))
    embed(["a file's chunk"])
    embed(["what is asked"], question=True)
    assert server.sent == [
        "search_document: a file's chunk",
        "search_query: what is asked",
    ]
    # Whatever its tag: a hub's folder for it, and LM Studio's name.
    for model in (
        "nomic-ai/nomic-embed-text-v1.5",
        "text-embedding-nomic-embed-text-v1.5",
    ):
        named = Embedder(provider=embedders.OPENAI, model=model)
        assert named.prefixes == OLLAMA.prefixes
    assert OLLAMA.name == "ollama:nomic-embed-text+prefixes"


def test_a_model_that_leads_only_a_question_is_sent_a_document_bare() -> None:
    """The in-process default (bge) was trained with an instruction ahead
    of a question and nothing ahead of a document."""
    server = _Server(("bge-small-en-v1.5",))
    bge = Embedder(provider=embedders.OLLAMA, model="bge-small-en-v1.5", url="http://o")
    embed = embedders.build(bge, transport=httpx.MockTransport(server))
    embed(["a chunk"])
    embed(["asked"], question=True)
    lead = "Represent this sentence for searching relevant passages: "
    assert server.sent == ["a chunk", lead + "asked"]
    local = Embedder.of(embedders.IN_PROCESS, None)
    assert local.prefixes == ("", lead) and local.name.endswith("+prefixes")


def test_a_model_with_no_task_prefixes_is_sent_the_text_as_it_is() -> None:
    server = _Server(("text-embedding-3-small",))
    openai = Embedder(provider=embedders.OPENAI, model="text-embedding-3-small")
    embed = embedders.build(openai, key="sk-x", transport=httpx.MockTransport(server))
    embed(["a chunk"])
    embed(["asked"], question=True)
    assert server.sent == ["a chunk", "asked"]
    assert openai.name == "openai:text-embedding-3-small"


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


# Whatever this stack's own servers, none, unless a case names one. The
# inference component's is a setting only where the component is.
_COMPONENT = "EMBEDDINGS_BASE_URL" in Settings.model_fields
_NO_SERVER: dict[str, Any] = {"RAG_EMBEDDING_URL": None} | (
    {"EMBEDDINGS_BASE_URL": None} if _COMPONENT else {}
)


def test_openais_key_goes_to_no_other_server() -> None:
    """Ollama, or a server at RAG_EMBEDDING_URL, is never handed it."""

    def key(**set_to: str | None) -> str | None:
        set_to = _NO_SERVER | set_to
        settings = Settings(OPENAI_API_KEY="sk-openai", **set_to)  # type: ignore[arg-type]
        return RAGServiceConfig.from_settings(settings).embedding_key

    assert key(RAG_EMBEDDING_PROVIDER="openai") == "sk-openai"
    assert key(RAG_EMBEDDING_PROVIDER="ollama") is None
    assert key(RAG_EMBEDDING_PROVIDER="ollama", OLLAMA_API_KEY="o") == "o"
    assert key(RAG_EMBEDDING_PROVIDER="openai", RAG_EMBEDDING_URL="http://x") is None
    if _COMPONENT:
        served = key(RAG_EMBEDDING_PROVIDER="openai", EMBEDDINGS_BASE_URL="http://e")
        assert served is None


@pytest.mark.skipif(not _COMPONENT, reason="no inference component in this stack")
def test_the_inference_components_embeddings_server_is_asked_unless_another_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """From a shell on the host it is at 127.0.0.1, on the port ``make
    serve`` published."""

    monkeypatch.delenv("DOCKER_CONTAINER", raising=False)

    def url(**set_to: object) -> str | None:
        set_to = _NO_SERVER | set_to
        settings = Settings(RAG_EMBEDDING_PROVIDER="openai", **set_to)  # type: ignore[arg-type]
        return RAGServiceConfig.from_settings(settings).embedding_url

    served = {"EMBEDDINGS_BASE_URL": "http://embeddings:8080"}
    assert url(**served, EMBEDDINGS_HOST_PORT=41461) == "http://127.0.0.1:41461"
    assert url(**served, RAG_EMBEDDING_URL="http://mine:9") == "http://mine:9"
    # With no port resolved yet, the one compose publishes it on by
    # default (``speech_server.PUBLISHED``), not its container's.
    assert url(**served, EMBEDDINGS_HOST_PORT=None) == "http://127.0.0.1:8081"
    assert url() is None


@pytest.mark.asyncio
async def test_a_bare_model_name_is_its_latest_tag_and_no_other() -> None:
    other = httpx.MockTransport(_Server(models=("nomic-embed-text:v1.5",)))
    assert "ollama pull" in (await embedders.problem(OLLAMA, transport=other) or "")


@pytest.mark.skipif(not _COMPONENT, reason="no inference component in this stack")
def test_the_knowledge_base_says_which_engine_it_embeds_through() -> None:
    """For the inference overview's "used by" (``config.embeds_on``)."""
    from app.services.rag.config import embeds_on

    def on(**set_to: str | bool | None) -> str | None:
        return embeds_on(Settings(**(_NO_SERVER | set_to)))  # type: ignore[arg-type]

    served = {"EMBEDDINGS_BASE_URL": "http://embeddings:8080"}
    assert on(RAG_EMBEDDING_PROVIDER="openai", **served) == "embeddings"
    assert on(RAG_EMBEDDING_PROVIDER="ollama", **served) == "ollama"
    assert on(RAG_EMBEDDING_PROVIDER="openai") is None
    named = on(RAG_EMBEDDING_PROVIDER="openai", RAG_EMBEDDING_URL="http://x", **served)
    assert named is None
    assert on(RAG_EMBEDDING_PROVIDER="sentence-transformers", **served) is None
    assert on(RAG_EMBEDDING_PROVIDER="openai", RAG_ENABLED=False, **served) is None  # type: ignore[arg-type]
