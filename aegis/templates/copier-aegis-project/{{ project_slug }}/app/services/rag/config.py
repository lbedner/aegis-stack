"""
RAG service configuration.

Configuration management for RAG service including chunking settings,
vector store paths, and search parameters.
"""

from functools import cache
from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, Field

from app.core import embeddings_server
from app.core.secrets import Secret, probe
from app.services.rag import embedders
from app.services.rag.embedders import Embedder

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.services.rag.service import RAGService


async def _verify_hf_token(token: str) -> None:
    """Hugging Face's whoami answers 401 for a token it does not know."""
    await probe(
        "https://huggingface.co/api/whoami-v2",
        headers={"Authorization": f"Bearer {token}"},
    )


# What RAG reads (``app.core.secrets``): the embedding-model download from
# Hugging Face authenticates with this when it is set.
SECRETS = (
    Secret(
        "HF_TOKEN",
        owner="RAG (Hugging Face)",
        label="Hugging Face token",
        verify=_verify_hf_token,
    ),
)


def embeds_on(settings: "Settings") -> str | None:
    """The inference engine the knowledge base embeds through, by its id on
    the inference overview: Ollama, or the component's embeddings server.
    None with RAG off, and for a model in the app, OpenAI, or a server
    named at RAG_EMBEDDING_URL."""
    if not settings.RAG_ENABLED:
        return None
    provider = settings.RAG_EMBEDDING_PROVIDER
    if provider == embedders.OLLAMA:
        return embedders.OLLAMA
    own = provider == embedders.OPENAI and not settings.RAG_EMBEDDING_URL
    return embeddings_server.SLUG if own and embeddings_server.reach(settings) else None


class RAGServiceConfig(BaseModel):
    """
    RAG service configuration that integrates with main app settings.

    Provides chunking, vector store, and search configuration.
    """

    enabled: bool = True
    persist_directory: str = Field(
        default="./data/chromadb",
        description="Directory for ChromaDB persistence",
    )
    embedding_provider: str = Field(
        default=embedders.IN_PROCESS,
        description="Embedding provider: 'sentence-transformers', 'ollama' or 'openai'",
    )
    embedding_model: str | None = Field(
        default=None,
        description="Embedding model (None = the provider's default)",
    )
    embedding_url: str | None = Field(
        default=None,
        description="The server that embeds: Ollama's, or one speaking "
        "OpenAI's API in OpenAI's place (None = OpenAI itself)",
    )
    embedding_key: str | None = Field(
        default=None,
        repr=False,  # a credential: never in a log line or a traceback
        description="The embedder's key: OpenAI's, or a model server's",
    )
    model_cache_dir: str | None = Field(
        default=None,
        description="Directory for model cache (None = system default)",
    )
    chunk_size: int = Field(
        default=2000, description="Maximum chunk size in characters"
    )
    chunk_overlap: int = Field(
        default=400, description="Overlap between chunks in characters"
    )
    default_top_k: int = Field(
        default=15, description="Default number of search results"
    )
    rerank_model: str = Field(
        default="",
        description="Hugging Face cross-encoder repo (onnx/model.onnx) for reranking; empty = off",
    )
    default_extensions: list[str] = Field(
        default=[".py", ".js", ".ts", ".tsx", ".md", ".yaml", ".yml", ".json", ".toml"],
        description="Default file extensions to include",
    )

    @classmethod
    def from_settings(cls, settings: "Settings") -> Self:
        """Create configuration from main application settings."""
        ollama = settings.RAG_EMBEDDING_PROVIDER == embedders.OLLAMA
        # Another server asked as OpenAI is: one named, else the inference
        # component's own (``inference[embeddings]``).
        served = settings.RAG_EMBEDDING_URL or embeddings_server.reach(settings)
        return cls(
            enabled=settings.RAG_ENABLED,
            persist_directory=settings.RAG_PERSIST_DIRECTORY,
            embedding_provider=settings.RAG_EMBEDDING_PROVIDER,
            embedding_model=settings.RAG_EMBEDDING_MODEL,
            embedding_url=settings.ollama_base_url_effective if ollama else served,
            # Each key goes only to its own: never OpenAI's to another
            # server asked in its place.
            # ponytail: no key for a server asked in OpenAI's place; add
            # a setting for one when a server asks.
            embedding_key=settings.OLLAMA_API_KEY or None
            if ollama
            else (None if served else settings.OPENAI_API_KEY),
            model_cache_dir=settings.RAG_MODEL_CACHE_DIR,
            chunk_size=settings.RAG_CHUNK_SIZE,
            chunk_overlap=settings.RAG_CHUNK_OVERLAP,
            default_top_k=settings.RAG_DEFAULT_TOP_K,
            rerank_model=getattr(settings, "RAG_RERANK_MODEL", "") or "",
        )

    @property
    def embedder(self) -> Embedder:
        """Who embeds, by these settings (``embedders.Embedder``)."""
        return Embedder.of(
            self.embedding_provider, self.embedding_model, self.embedding_url
        )

    def validate_configuration(self) -> list[str]:
        """
        Validate RAG service configuration and return list of issues.

        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []

        if not self.enabled:
            return errors

        if self.chunk_overlap >= self.chunk_size:
            errors.append(
                f"chunk_overlap ({self.chunk_overlap}) must be less than "
                f"chunk_size ({self.chunk_size})"
            )

        return errors


def get_rag_config(settings: "Settings") -> RAGServiceConfig:
    """Get RAG service configuration from application settings."""
    return RAGServiceConfig.from_settings(settings)


@cache
def get_rag_service() -> "RAGService":
    """The process's RAG service: one vector store client and embedding
    model for the API, Overseer, chat and the CLI. Built on first use, after
    the process has booted, so a chunk size or top-k saved in the Overseer
    applies."""
    from app.core.config import settings
    from app.services.rag.service import RAGService  # it imports this module

    return RAGService(get_rag_config(settings))
