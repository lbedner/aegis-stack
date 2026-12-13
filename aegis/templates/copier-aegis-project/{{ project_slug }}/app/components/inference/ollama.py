"""The Ollama engine: its native ``/api`` read into the neutral shapes
(``engine``), and models loaded and freed through ``/api/generate``."""

import asyncio
import re
from typing import Any

import httpx
from pydantic import BaseModel, ConfigDict

from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    ModelDetails,
    RunningModel,
)
from app.core.config import settings
from app.core.log import logger


def _windows(shown: dict[str, Any]) -> tuple[int, int]:
    """``/api/show``'s window set on the model (``num_ctx``) and the most it
    was trained for, each 0 where unsaid."""
    own = re.search(r"^num_ctx\s+(\S+)", shown.get("parameters") or "", re.M)
    most = next(
        (v for k, v in (shown.get("model_info") or {}).items() if k.endswith(".context_length")),
        0,
    )
    return int(float(own[1])) if own else 0, int(most)


def _described(model: InferenceModel, shown: dict[str, Any]) -> InferenceModel:
    """``model`` as ``/api/show`` describes it: its capabilities, the window
    it was trained for, and the make ``/api/tags`` leaves out of an MLX
    model; what the list said is kept where the show says nothing."""
    listed = model.details.model_dump(exclude_defaults=True)
    details = (shown.get("details") or {}) | listed
    details.setdefault("context_length", _windows(shown)[1])
    return model.model_copy(
        update={
            "details": ModelDetails.model_validate(details),
            "capabilities": shown.get("capabilities") or model.capabilities,
        }
    )


class _Tags(BaseModel):
    """``/api/tags``: the installed models."""

    model_config = ConfigDict(extra="ignore")

    models: list[InferenceModel] = []


class _Ps(BaseModel):
    """``/api/ps``: the models in memory."""

    models: list[RunningModel] = []


class OllamaEngine(BaseInferenceEngine):
    """A local Ollama server."""

    NAME = "ollama"
    LABEL = "Ollama"
    DEFAULT_URL = "http://localhost:11434"
    START = "ollama serve"
    ADD_MODEL = "ollama pull <model>"

    async def _version(self, client: httpx.AsyncClient) -> str | None:
        try:
            return (await self._get(client, "/api/version"))["version"]
        except Exception as e:
            logger.debug(f"Failed to fetch Ollama version: {e}")
            return None

    async def fetch_models(self) -> list[InferenceModel]:
        async with self._client() as client:
            return _Tags.model_validate(await self._get(client, "/api/tags")).models

    async def _holds(self, client: httpx.AsyncClient, model: str) -> bool:
        """``/api/ps`` alone: the models in memory."""
        running = _Ps.model_validate(await self._get(client, "/api/ps")).models
        return any(model in (m.name, m.model) for m in running)

    async def _move(self, action: str, model_name: str) -> None:
        """An empty ``/api/generate``: loads the model and keeps it as long
        as a chat turn does (``OLLAMA_KEEP_ALIVE``), or (``keep_alive`` 0)
        frees it now; generates nothing."""
        loading = action == "load"
        keep = settings.OLLAMA_KEEP_ALIVE if loading else 0
        await self._post(
            "/api/generate",
            {"model": model_name, "prompt": "", "keep_alive": keep},
            60.0 if loading else 30.0,
        )

    async def describe(self, models: list[InferenceModel]) -> list[InferenceModel]:
        """Each of ``models`` as ``/api/show`` describes it (``_described``);
        one Ollama will not describe as listed."""
        async with self._client(60.0) as client:
            shown = await self._shows(client, [m.name for m in models])
        return [
            _described(m, shown[m.name]) if m.name in shown else m for m in models
        ]

    async def _shows(
        self, client: httpx.AsyncClient, names: list[str]
    ) -> dict[str, dict[str, Any]]:
        """``/api/show`` for each of ``names`` at once; one Ollama will not
        describe is warned of and left out."""
        answers = await asyncio.gather(
            *(self._ask(client, "/api/show", {"model": n}) for n in names),
            return_exceptions=True,
        )
        shown = {}
        for name, show in zip(names, answers, strict=True):
            if isinstance(show, BaseException):
                logger.warning(f"Ollama would not describe {name}: {show}")
            else:
                shown[name] = show
        return shown

    async def fit_context(self, models: list[str]) -> dict[str, int]:
        """Each model's window, set on the model (``num_ctx``): a chat turn
        over the OpenAI-compatible API cannot send one, and a model loaded
        without it runs at Ollama's default, cutting the start of a longer
        prompt. ``OLLAMA_CONTEXT`` up to what the model was trained for; a
        larger window a model already has is kept, and a model Ollama will
        not describe is left as it is."""
        want = settings.OLLAMA_CONTEXT
        if not want:
            return {}
        windows: dict[str, int] = {}
        async with self._client(60.0) as client:
            for name, show in (await self._shows(client, models)).items():
                own, most = _windows(show)
                fit = min(want, most) if most else want
                if fit > own:
                    await self._ask(
                        client,
                        "/api/create",
                        {
                            "model": name,
                            "from": name,
                            "parameters": {"num_ctx": fit},
                            "stream": False,
                        },
                    )
                windows[name] = max(fit, own)
        return windows

    async def get_server_status(self) -> InferenceServerStatus:
        """In one connection: the installed models' ``/api/tags`` also
        answers whether the server is there (a failed read is
        "unavailable"), then the version and the running models together."""
        async with self._client() as client:
            try:
                tags = await self._get(client, "/api/tags")
            except (httpx.HTTPError, ValueError):
                return InferenceServerStatus(available=False)
            version, ps = await asyncio.gather(
                self._version(client), self._get(client, "/api/ps")
            )
        running_models = _Ps.model_validate(ps).models
        return InferenceServerStatus(
            available=True,
            version=version,
            running_models=running_models,
            installed_models=_Tags.model_validate(tags).models,
            total_vram_gb=round(sum(m.size_vram_gb for m in running_models), 2),
        )
