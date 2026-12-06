"""The Splash engine: a ``splash serve`` read into the neutral shapes
(``engine``).

Splash serves the one model it was started with (``--model``), on Apple
silicon, so that model is what it has, and it has no load or unload.
``/v1/models`` lists it, and each further name it was given
(``--served-model-name``) as an entry whose ``root`` is the model; a turn
asking for any other name is refused (404). What it weighs, what the engine
holds in memory and whether the weights are there now come from ``/status``:
idle, it frees them, and restores them on the next request. No path says
which Splash it is, so it reports no version.
"""

import asyncio
import shlex
from typing import Any

import httpx

from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    ModelDetails,
    RunningModel,
)
from app.core.config import settings
from app.core.constants import CONTAINER_HOST

# Its own default, 8000, is the app's.
PORT = 8095


def serve_command(model: str, port: int, extra: str = "") -> list[str]:
    """Splash serving ``model`` (a Hugging Face ``owner/repo[:variant]``,
    downloaded at the first start) where the app's containers reach it
    (``make splash`` runs it): it refuses a Host it was not started
    accepting (403), whatever address it listens on. ``extra`` is any
    further flags, as typed."""
    return [
        "splash",
        "serve",
        "--model",
        model,
        "--port",
        str(port),
        "--allowed-host",
        CONTAINER_HOST,
        *shlex.split(extra),
    ]


def _capabilities(entry: dict[str, Any]) -> list[str]:
    """What the model takes, as Ollama names them. Every model Splash
    serves calls tools: it is built to drive coding agents."""
    caps = ["completion", "tools"]
    if entry.get("vision"):
        caps.append("vision")
    if (entry.get("reasoning") or {}).get("thinks"):
        caps.append("thinking")
    return caps


def _served(listing: dict[str, Any], status: dict[str, Any]) -> list[InferenceModel]:
    """The model it was started with: an entry with a ``root`` is another
    name for it. Its size is its weights (``/status``)."""
    memory = (status.get("memory_plan") or {}).get("model", {}).get("memory", {})
    return [
        InferenceModel(
            name=entry["id"],
            model=entry["id"],
            size=memory.get("target_weights_bytes") or 0,
            details=ModelDetails(context_length=entry.get("context_length") or 0),
            capabilities=_capabilities(entry),
        )
        for entry in listing.get("data", [])
        if not entry.get("root")
    ]


def _in_memory(status: dict[str, Any]) -> bool:
    """Whether the weights are in memory and it is taking requests: not
    while it starts, nor once it has released them."""
    released = (status.get("weights") or {}).get("released")
    return bool(status.get("ready")) and not released


class SplashEngine(BaseInferenceEngine):
    """A local Splash server: one model."""

    NAME = "splash"
    LABEL = "Splash"
    DEFAULT_URL = f"http://localhost:{PORT}"
    START = " ".join(serve_command("<owner/repo[:variant]>", PORT))
    ADD_MODEL = "its --model, downloaded at the first start (make splash)"

    async def _read(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """``/v1/models`` and ``/status``, read together."""
        async with self._client() as client:
            listing, status = await asyncio.gather(
                self._get(client, "/v1/models"), self._get(client, "/status")
            )
        return listing, status

    async def fetch_models(self) -> list[InferenceModel]:
        return _served(*await self._read())

    async def _move(self, action: str, model_name: str) -> None:
        """It serves the model it was started with, and refuses."""
        raise ValueError(f"{self.LABEL} serves the one model it was started with")

    async def _holds(self, client: httpx.AsyncClient, model: str) -> bool:
        """Whether its one model's weights are in memory (``_in_memory``)."""
        return _in_memory(await self._get(client, "/status"))

    async def fit_context(self, models: list[str]) -> dict[str, int]:
        """The window chat sizes its history to: ``SPLASH_CONTEXT``, up to
        what the server holds (0: all of it). Said here, so the catalog has
        it while the weights are released too."""
        async with self._client() as client:
            holds = (await self._get(client, "/status")).get("maximum_context_tokens")
        return dict.fromkeys(models, min(settings.SPLASH_CONTEXT or holds, holds))

    async def get_server_status(self) -> InferenceServerStatus:
        """A failed read (down, or still loading its model) is
        "unavailable". Its one model is loaded unless its weights are
        released (``_in_memory``), at the context the server holds
        (``maximum_context_tokens``); what it holds in memory is the whole
        engine's: weights, draft model and caches."""
        try:
            listing, status = await self._read()
        except (httpx.HTTPError, ValueError):
            return InferenceServerStatus(available=False)
        held = (status.get("memory_actual") or {}).get("current_bytes") or 0
        served = _served(listing, status)
        context = status.get("maximum_context_tokens") or 0
        warm = served if _in_memory(status) else []
        return InferenceServerStatus(
            available=True,
            running_models=[RunningModel.of(m, context, held) for m in warm],
            installed_models=served,
            total_vram_gb=round(held / (1024**3), 2),
            can_load_unload=False,
        )
