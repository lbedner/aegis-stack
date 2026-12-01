"""Who turns text into vectors, apart from where the vectors are stored:
the store (``vectorstore``) is handed vectors and never embeds, so either
may change without the other.

Three providers. ``sentence-transformers`` runs the model in this process
(torch, where the stack ships it). ``openai`` and ``ollama`` ask a server
over HTTP, the same OpenAI-shaped ``/v1/embeddings`` either way, so the
app needs no embedding library for them; ``RAG_EMBEDDING_URL`` points
``openai`` at any other server that speaks it (llama.cpp, LM Studio).

A collection's vectors are comparable only with vectors of the model that
made them, so each collection records its ``Embedder.name``."""

from collections.abc import Callable
from importlib.util import find_spec
from typing import Any, Protocol, Self

import httpx
from pydantic import BaseModel, ConfigDict

from app.core import cpus
from app.core.log import logger

IN_PROCESS = "sentence-transformers"
OPENAI = "openai"
OLLAMA = "ollama"
# The model each embeds with when ``RAG_EMBEDDING_MODEL`` names none.
DEFAULT_MODELS = {
    IN_PROCESS: "BAAI/bge-small-en-v1.5",
    OPENAI: "text-embedding-3-small",
    OLLAMA: "nomic-embed-text",
}
OPENAI_URL = "https://api.openai.com"
TEXTS = 64  # texts a request carries
TIMEOUT = 300.0  # a batch on a CPU-only model server is slow, not gone
PROBE = 3.0  # to reach a server, or to ask it what it holds

# What a model trained with a task prefix wants ahead of each text, a
# document's then a question's, by what its name holds (a server lists it
# under its own: a tag, a hub folder, LM Studio's ``text-embedding-``).
# Sent bare, both land in one space and the ranking is weaker; a model
# not here is sent the text as it is.
# BGE's English models lead a question alone.
_BGE = ("", "Represent this sentence for searching relevant passages: ")
TASK_PREFIXES = {
    "nomic-embed-text": ("search_document: ", "search_query: "),
    "bge-small-en": _BGE,
    "bge-base-en": _BGE,
    "bge-large-en": _BGE,
}


Bare = Callable[[list[str]], list[list[float]]]  # texts as they are sent


class Embed(Protocol):
    """Texts to vectors; ``question`` for what is asked, not what is kept."""

    def __call__(
        self, texts: list[str], question: bool = False
    ) -> list[list[float]]: ...


class EmbedderError(Exception):
    """The embedder could not be built, or did not answer."""


class Embedder(BaseModel):
    """What embeds: its provider, its model and, for a server, where."""

    model_config = ConfigDict(frozen=True)

    provider: str
    model: str
    url: str | None = None

    @classmethod
    def of(cls, provider: str, model: str | None, url: str | None = None) -> Self:
        """``provider`` with ``model``, or its own default when none is
        named. EmbedderError for a provider there is none of."""
        if provider not in DEFAULT_MODELS:
            known = ", ".join(DEFAULT_MODELS)
            raise EmbedderError(f"No embedding provider {provider!r}: one of {known}.")
        return cls(provider=provider, model=model or DEFAULT_MODELS[provider], url=url)

    @property
    def prefixes(self) -> tuple[str, str]:
        """What leads a document, and a question (``TASK_PREFIXES``)."""
        model = self.model.lower()
        found = (lead for held, lead in TASK_PREFIXES.items() if held in model)
        return next(found, ("", ""))

    @property
    def name(self) -> str:
        """What a collection records of who embedded it: with its task
        prefixes where it is sent them, so one the same model embedded
        bare reads as another embedder's, to be read again."""
        prefixed = "+prefixes" if any(self.prefixes) else ""
        return f"{self.provider}:{self.model}{prefixed}"

    @property
    def in_process(self) -> bool:
        return self.provider == IN_PROCESS

    @property
    def is_openai(self) -> bool:
        """OpenAI itself, not another server asked in its place."""
        return self.provider == OPENAI and not self.url

    @property
    def base_url(self) -> str:
        return (self.url or OPENAI_URL).rstrip("/")


# A collection's metadata key for who embedded it (``Embedder.name``).
EMBEDDER = "embedder"
# What Chroma recorded of its own embedding functions, for a collection
# made before ``EMBEDDER`` was: its name for each, to our provider's.
_CHROMA_NAMES = {
    "sentence_transformer": IN_PROCESS,
    "openai": OPENAI,
}


def made_by(collection: Any) -> str | None:
    """Who embedded ``collection``: what it recorded, or what Chroma did
    for one made before; None when neither says."""
    if recorded := (collection.metadata or {}).get(EMBEDDER):
        return str(recorded)
    was = (getattr(collection, "configuration_json", None) or {}).get(
        "embedding_function"
    ) or {}
    provider = _CHROMA_NAMES.get(was.get("name", ""))
    model = (was.get("config") or {}).get("model_name")
    return f"{provider}:{model}" if provider and model else None


def build(
    embedder: Embedder,
    key: str | None = None,
    *,
    cache_dir: str | None = None,
    threads: int | None = None,
    transport: httpx.BaseTransport | None = None,
) -> Embed:
    """The function that embeds as ``embedder`` says; ``key`` is OpenAI's
    key, a model server's (seldom set) or the Hugging Face token the local
    model downloads with. Blocking: built and called off the loop."""
    check(embedder, key)
    if embedder.in_process:
        bare = _in_process(embedder.model, key, cache_dir, threads)
    else:
        bare = _served(embedder, key, transport)

    def embed(texts: list[str], question: bool = False) -> list[list[float]]:
        lead = embedder.prefixes[question]
        return bare([lead + text for text in texts] if lead else texts)

    return embed


async def problem(
    embedder: Embedder,
    key: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> str | None:
    """What stops ``embedder`` embedding, or None: a model server that
    does not answer or lacks the model, OpenAI with no key, the local
    model's library not installed. Nothing is embedded and OpenAI is not
    called: cheap enough for a health check."""
    try:
        check(embedder, key)
    except EmbedderError as e:
        return str(e)
    if embedder.in_process or embedder.is_openai:
        return None
    try:
        async with httpx.AsyncClient(timeout=PROBE, transport=transport) as client:
            answer = await client.get(
                f"{embedder.base_url}/v1/models", headers=_headers(key)
            )
            answer.raise_for_status()
            held = [m["id"] for m in answer.json()["data"]]
    except (httpx.HTTPError, KeyError, ValueError) as e:
        return f"{embedder.base_url} did not answer: {type(e).__name__}"
    # Ollama reads a bare name as its ``latest`` tag.
    if embedder.model in held or f"{embedder.model}:latest" in held:
        return None
    if embedder.provider == OLLAMA:
        return f"Ollama holds no {embedder.model}: ollama pull {embedder.model}"
    return f"{embedder.base_url} holds no {embedder.model}"


def pull(embedder: Embedder, key: str | None = None) -> None:
    """Have Ollama pull ``embedder``'s model: minutes, the first time.
    EmbedderError when it does not."""
    url = f"{embedder.base_url}/api/pull"
    try:
        answer = httpx.post(
            url,
            json={"model": embedder.model, "stream": False},
            headers=_headers(key),
            timeout=None,
        )
        answer.raise_for_status()
    except httpx.HTTPStatusError as e:
        raise EmbedderError(f"{url} refused: {e.response.text[:300]}") from e
    except httpx.HTTPError as e:
        raise EmbedderError(f"{url} did not answer: {type(e).__name__}") from e


def check(embedder: Embedder, key: str | None) -> None:
    """EmbedderError for what is known without asking anyone: the local
    model's library not installed, OpenAI with no key."""
    if embedder.in_process and find_spec("sentence_transformers") is None:
        raise EmbedderError(
            "sentence-transformers is not installed in this stack: set "
            "RAG_EMBEDDING_PROVIDER to ollama or openai."
        )
    if embedder.is_openai and not key:
        raise EmbedderError(
            "OpenAI embeddings need a key: set OPENAI_API_KEY in your environment."
        )


def _headers(key: str | None) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"} if key else {}


def _served(
    embedder: Embedder, key: str | None, transport: httpx.BaseTransport | None
) -> Bare:
    """Embeds by asking ``embedder``'s server, ``TEXTS`` texts a request,
    over one kept connection (every question asks; calls come one at a
    time). A server that cannot be reached is given up on in seconds, a
    slow answer waited for."""
    url = f"{embedder.base_url}/v1/embeddings"
    client = httpx.Client(
        timeout=httpx.Timeout(TIMEOUT, connect=PROBE),
        headers=_headers(key),
        transport=transport,
    )

    def embed(texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for at in range(0, len(texts), TEXTS):
            asked = {"model": embedder.model, "input": texts[at : at + TEXTS]}
            try:
                answer = client.post(url, json=asked)
                answer.raise_for_status()
                data = sorted(answer.json()["data"], key=lambda d: d["index"])
            except httpx.HTTPStatusError as e:
                raise EmbedderError(f"{url} refused: {e.response.text[:300]}") from e
            except (httpx.HTTPError, KeyError, ValueError) as e:
                raise EmbedderError(f"{url} did not answer: {type(e).__name__}") from e
            vectors += [d["embedding"] for d in data]
        return vectors

    return embed


def _in_process(
    model: str, token: str | None, cache_dir: str | None, threads: int | None
) -> Bare:
    """Embeds in this process, with sentence-transformers."""
    import logging
    import os

    # Keep the model's load quiet for clean CLI output: no download
    # progress bar (set before those libraries import, below), the
    # download authenticated when a token is set (which drops the
    # "unauthenticated requests" warning), no INFO load line.
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    if token:
        os.environ.setdefault("HF_TOKEN", token)
    logging.getLogger("sentence_transformers").setLevel(logging.WARNING)
    # Threads by the container's CPUs, not the machine's: a capped
    # container would otherwise starve.
    import torch

    torch.set_num_threads(threads or cpus.spare_one())

    from sentence_transformers import SentenceTransformer

    logger.debug("rag.embedder.in_process", model=model, cache_dir=cache_dir)
    # ``cache_folder`` for local development; in Docker the
    # SENTENCE_TRANSFORMERS_HOME variable says where.
    loaded = SentenceTransformer(model, cache_folder=cache_dir)

    def embed(texts: list[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in loaded.encode(texts)]

    return embed
