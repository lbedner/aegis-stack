"""The embeddings server the inference component runs
(``inference[embeddings]``): llama.cpp holding one embedding model, which
RAG embeds through (``rag.config``) in place of a model in the app.
Reaching it is the speech server's rule (``speech_server.reach``).
"""

from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.core import speech_server
from app.core.figures import FIGURES
from app.core.speech_server import WAIT_SECONDS

NAME = "llama.cpp embeddings"
# Its id (the inference overview's and its sampler's), and its
# ``inference[...]`` name.
SLUG = "embeddings"
SETTING = "EMBEDDINGS_BASE_URL"
ADD = f"aegis add inference[{SLUG}]"
HOW_TO_ADD = "Run the knowledge base's embedding model in a container, not the app"


class EmbeddingsServerReading(BaseModel):
    """The server as it answered: up or down, the models it holds (llama.cpp
    keeps the one it serves in memory), and why it could not be read."""

    model_config = FIGURES

    base_url: str
    available: bool
    models: list[str] = Field(default_factory=list)
    error: str | None = None


def reach(settings: Any) -> str | None:
    """Where this process reaches it (``speech_server.reach``)."""
    return speech_server.reach(settings, SETTING)


async def read(url: str) -> EmbeddingsServerReading:
    """The server at ``url`` as it answers now; unavailable, and why, where
    it cannot be read."""
    try:
        async with httpx.AsyncClient(timeout=WAIT_SECONDS) as client:
            listed = await client.get(f"{url.rstrip('/')}/v1/models")
        listed.raise_for_status()
        models = sorted(m["id"] for m in listed.json()["data"])
        return EmbeddingsServerReading(base_url=url, available=True, models=models)
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        return EmbeddingsServerReading(base_url=url, available=False, error=repr(e))
