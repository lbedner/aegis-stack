"""The llama.cpp engine: a ``llama-server`` read into the neutral shapes
(``engine``).

A single-model server serves the one model it was started with (``-m``,
``-hf``), so that model is both what it has and what it runs, and it has no
load or unload. What the model is comes from ``/v1/models``' ``data[].meta``;
the Ollama-shaped ``models`` list beside it has every field empty, and
``/api/*`` is not there: it is not an Ollama server.

A router (``--models-dir``; ``/props`` says ``role: router``) serves every
model in that folder and in llama.cpp's download cache, loading and freeing
them on request (``/models/load``, ``/models/unload``). Its ``/v1/models``
gives each one's status and trained context; what one can do is read from
its own ``/props?model=``, and only for a loaded one, asked with
``autoload=false``: without it, asking of an unloaded one loads it.
"""

import asyncio
from pathlib import Path
import shlex
import struct
from typing import Any, ClassVar
from urllib.parse import urlencode

import httpx

from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    ModelDetails,
    RunningModel,
)
from app.components.inference.metrics import Series


def _capabilities(props: dict[str, Any]) -> list[str]:
    """What the chat template and the loaded model take, as Ollama names them."""
    caps = ["completion"]
    if props.get("chat_template_caps", {}).get("supports_tool_calls"):
        caps.append("tools")
    if props.get("modalities", {}).get("vision"):
        caps.append("vision")
    return caps


def _routing(listing: dict[str, Any]) -> bool:
    """A router lists each model with its status; one model, without."""
    return any("status" in entry for entry in listing.get("data", []))


def _warm(entry: dict[str, Any]) -> bool:
    """In memory: a router's model when its status says so; a single-model
    server's one model whenever it answers."""
    status = entry.get("status")
    return status is None or status.get("value") == "loaded"


def _served(
    listing: dict[str, Any],
    props: dict[str, Any],
    loaded: dict[str, dict[str, Any]] | None = None,
) -> list[tuple[InferenceModel, bool, int]]:
    """Each model, whether it is in memory, and the context it serves
    (``meta.n_ctx``; a router knows only the trained one, unloaded). What
    it can do is the server's ``props`` on a single-model server; on a
    router, its own (``loaded``), unknown (None) for one not loaded."""
    models = []
    for entry in listing.get("data", []):
        own = props if loaded is None else loaded.get(entry["id"])
        meta = entry.get("meta") or {}
        params = meta.get("n_params") or 0
        model = InferenceModel(
            name=entry["id"],
            model=entry["id"],
            size=meta.get("size") or 0,
            details=ModelDetails(
                format="gguf",
                parameter_size=f"{params / 1e9:.1f}B" if params else "",
                quantization_level=meta.get("ftype", ""),
                context_length=meta.get("n_ctx_train")
                or entry.get("context_length")
                or 0,
                embedding_length=meta.get("n_embd") or 0,
            ),
            capabilities=None if own is None else _capabilities(own),
        )
        models.append((model, _warm(entry), meta.get("n_ctx") or 0))
    return models


# A GGUF declares a multi-token prediction (MTP) head with this key.
MTP_KEY = b".nextn_predict_layers"
GGUF_UINT32 = 4


def mtp_layers(path: Path) -> int:
    """How many MTP layers the GGUF at ``path`` declares
    (``<arch>.nextn_predict_layers``); 0 for none or an unreadable file.

    ponytail: a byte search of the header's first MiB, not a GGUF parse.
    Every writer seen (llama.cpp, Ollama, unsloth) puts the architecture's
    keys in the first few KB, before the tokenizer arrays; a model whose key
    lands later is served without drafting.
    """
    try:
        with path.open("rb") as f:
            head = f.read(1 << 20)
    except OSError:
        return 0
    at = head.find(MTP_KEY)
    try:
        kind, value = struct.unpack_from("<II", head, at + len(MTP_KEY))
    except struct.error:
        return 0
    return value if at >= 0 and kind == GGUF_UINT32 else 0


def mtp_preset(folder: Path, drafts: int) -> str:
    """A router preset (``--models-preset``) that drafts ``drafts`` tokens
    ahead with each model in ``folder`` that has an MTP head, by the name
    the router lists it under (a file's stem, a folder's name: a model split
    into parts is a folder, its first part read).

    ponytail: a name with a tag (a file the user named ``x:27b``; Ollama's
    links carry none) is left out. llama.cpp reads a preset's tag as a quant
    and upper-cases it (``x:27B``), so the preset is a second model beside
    the folder's, never the folder's own (``dedup-cache-models`` does not
    merge them); such a model runs without drafting until llama.cpp matches
    the two.
    """
    sections = []
    for entry in sorted(folder.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            first = min(entry.glob("*.gguf"), default=None)
            name = entry.name
        else:
            first = entry if entry.suffix == ".gguf" else None
            name = entry.stem
        if first is not None and ":" not in name and mtp_layers(first):
            sections.append(
                f"[{name}]\nspec-type = draft-mtp\nspec-draft-n-max = {drafts}\n"
            )
    return "\n".join(sections)


def router_command(
    folder: str, port: int, context: int, extra: str = "", preset: str | None = None
) -> list[str]:
    """A llama-server router over ``folder``, with the flags chat needs
    (``make llama`` runs it); ``extra`` is any further flags, as typed, and
    ``preset`` a file of per-model ones (``mtp_preset``).
    One model in memory at a time: picking another unloads the last, and
    two large ones at once fail with "Compute error"."""
    return [
        "llama-server",
        "--models-dir",
        folder,
        "--jinja",
        "-c",
        str(context),
        "--metrics",
        "--models-max",
        "1",
        "--port",
        str(port),
        *shlex.split(extra),
        *(["--models-preset", preset] if preset else []),
    ]


class LlamaCppEngine(BaseInferenceEngine):
    """A local llama.cpp ``llama-server``: a router, or one model."""

    NAME = "llamacpp"
    LABEL = "llama.cpp"
    DEFAULT_URL = "http://localhost:8080"
    START = " ".join(router_command("<folder>", 8080, 32768))
    ADD_MODEL = "a .gguf in its --models-dir (make llama links Ollama's in)"
    # ``/metrics`` (``--metrics``) counts tokens and requests, never memory.
    REPORTS_MEMORY = False
    METRICS: ClassVar[dict[str, Series]] = {
        "writing_tokens_per_second": "llamacpp:predicted_tokens_seconds",
        "reading_tokens_per_second": "llamacpp:prompt_tokens_seconds",
        "decode_tokens": "llamacpp:tokens_predicted_total",
        "decode_seconds": "llamacpp:tokens_predicted_seconds_total",
        "prefill_tokens": "llamacpp:prompt_tokens_total",
        "prefill_seconds": "llamacpp:prompt_seconds_total",
        "cache_reused_tokens": "llamacpp:prompt_tokens_cached_total",
        "cache_prompt_tokens": "llamacpp:prompt_tokens_total",
        "drafted_tokens": "llamacpp:spec_decode_num_draft_tokens_total",
        "accepted_draft_tokens": "llamacpp:spec_decode_num_accepted_tokens_total",
        "processing": "llamacpp:requests_processing",
        "queued": "llamacpp:requests_deferred",
    }

    async def _read(
        self,
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, Any]] | None]:
        """``/v1/models`` and ``/props``, read together, and on a router
        each loaded model's own props (``_served``)."""
        async with self._client() as client:
            listing, props = await asyncio.gather(
                self._get(client, "/v1/models"), self._get(client, "/props")
            )
            if not _routing(listing):
                return listing, props, None
            warm = [e["id"] for e in listing["data"] if _warm(e)]
            own = await asyncio.gather(*(self._own(client, m) for m in warm))
        return listing, props, {m: p for m, p in zip(warm, own, strict=True) if p}

    async def _own(self, client: httpx.AsyncClient, model: str) -> dict[str, Any]:
        """A loaded model's props, never loading it (``autoload=false``):
        one freed since the listing answers 400, and says nothing ({})."""
        query = urlencode({"model": model, "autoload": "false"})
        try:
            return await self._get(client, f"/props?{query}")
        except httpx.HTTPStatusError:
            return {}

    async def fetch_models(self) -> list[InferenceModel]:
        return [model for model, _, _ in _served(*await self._read())]

    async def _move(self, action: str, model_name: str) -> None:
        """A router's ``/models/load`` or ``/models/unload``; a single-model
        server has neither (it serves the model it was started with), and
        refuses."""
        await self._post(f"/models/{action}", {"model": model_name}, 60.0)

    async def _holds(self, client: httpx.AsyncClient, model: str) -> bool:
        """Whether ``model`` is in memory (``_warm``); a single-model server
        answers on its one, whatever the turn calls it (it fails while it
        loads)."""
        listing = await self._get(client, "/v1/models")
        entries = listing.get("data", [])
        if not _routing(listing):
            return True
        return any(e["id"] == model and _warm(e) for e in entries)

    async def get_server_status(self) -> InferenceServerStatus:
        """A failed read (down, or still loading its model: 503) is
        "unavailable". A single-model server's one model is loaded; a
        router's are as it says, and it loads and frees them."""
        try:
            listing, props, loaded = await self._read()
        except (httpx.HTTPError, ValueError):
            return InferenceServerStatus(available=False)
        served = _served(listing, props, loaded)
        return InferenceServerStatus(
            available=True,
            version=props.get("build_info"),
            running_models=[
                RunningModel.of(m, context) for m, warm, context in served if warm
            ],
            installed_models=[m for m, _, _ in served],
            can_load_unload=_routing(listing),
        )
