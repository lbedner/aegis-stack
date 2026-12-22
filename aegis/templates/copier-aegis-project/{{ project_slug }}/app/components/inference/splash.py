"""The Splash engine: a ``splash serve`` read into the neutral shapes
(``engine``).

Splash serves the one model it was started with (``--model``), on Apple
silicon, so that model is what it has, and it has no load or unload.
``/v1/models`` lists it, and each further name it was given
(``--served-model-name``) as an entry whose ``root`` is the model; a turn
asking for any other name is refused (404). What it weighs, what the engine
holds in memory and whether the weights are there now come from ``/status``:
idle, it frees them, and restores them on the next request. No path says
which Splash it is: its version is its binary's (``splash --version``),
where it is installed.
"""

import asyncio
from asyncio.subprocess import PIPE
import shlex
from typing import Any, ClassVar

import httpx

from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    ModelDetails,
    RunningModel,
)
from app.components.inference.library import MODEL_ID, ModelLibrary
from app.components.inference.metrics import Series
from app.components.inference.splash_library import SplashLibrary
from app.core.config import settings
from app.core.constants import CONTAINER_HOST

# Where Homebrew gets it.
TAP = "incoai/tap/splash"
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


# How long its weights may take to come back from the SSD.
WARM_SECONDS = 180.0


class SplashEngine(BaseInferenceEngine):
    """A local Splash server: one model."""

    NAME = "splash"
    LABEL = "Splash"
    DEFAULT_URL = f"http://localhost:{PORT}"
    START = " ".join(serve_command("<owner/repo[:variant]>", PORT))
    ADD_MODEL = "inference download <owner/repo>"
    NEEDS: ClassVar[dict[str, str]] = {"glimmer-1.5": "1.9.0"}
    UPGRADE = f"brew upgrade {TAP}"
    RESTARTS = True
    MODEL_SETTING = "SPLASH_MODEL"
    # What its ``/metrics`` gives (``EngineMetrics``), by series name.
    METRICS: ClassVar[dict[str, Series]] = {
        "writing_tokens_per_second": "splash_decode_tokens_per_second",
        "reading_tokens_per_second": "splash_prefill_tokens_per_second",
        "decode_tokens": "splash_decode_output_tokens_total",
        "decode_seconds": ("splash_decode_wall_milliseconds_total", 0.001),
        "prefill_tokens": "splash_prefill_input_tokens_total",
        "prefill_seconds": ("splash_prefill_wall_milliseconds_total", 0.001),
        "first_token_p50_ms": "splash_ttft_p50_milliseconds",
        "first_token_p95_ms": "splash_ttft_p95_milliseconds",
        "between_tokens_p50_ms": "splash_itl_p50_milliseconds",
        "between_tokens_p95_ms": "splash_itl_p95_milliseconds",
        "stall_p99_ms": "splash_decode_gap_p99_milliseconds",
        "stall_max_ms": "splash_decode_gap_max_milliseconds",
        "cache_hit_ratio": "splash_cache_token_hit_ratio",
        "cache_hits": "splash_cache_hits_total",
        "cache_misses": "splash_cache_cold_misses_total",
        "cache_reused_tokens": "splash_cache_reused_tokens_total",
        "cache_prompt_tokens": "splash_cache_prompt_tokens_total",
        "cache_disk_tokens": "splash_cache_reused_disk_tokens_total",
        "draft_acceptance_ratio": "splash_draft_acceptance_ratio",
        "drafted_tokens": "splash_drafted_tokens_total",
        "accepted_draft_tokens": "splash_accepted_draft_tokens_total",
        "requests_submitted": "splash_requests_submitted_total",
        "requests_completed": "splash_requests_completed_total",
        "requests_cancelled": "splash_requests_cancelled_total",
        "requests_timed_out": "splash_requests_timed_out_total",
        "requests_failed": "splash_requests_failed_total",
        "requests_refused": "splash_capacity_failures_total",
        "processing": "splash_frontend_active",
        "queued": "splash_scheduler_queued",
        "oldest_wait_ms": "splash_admission_oldest_wait_milliseconds",
        "memory_bytes": "splash_memory_current_bytes",
        "memory_peak_bytes": "splash_memory_peak_bytes",
        "memory_limit_bytes": "splash_memory_limit_bytes",
        "kv_bytes": "splash_kv_allocated_bytes",
        "saved_states": "splash_state_entries",
        "denied_reservations": "splash_memory_denied_reservations_total",
        "memory_pressure": "splash_memory_pressure",
        "thermal_state": "splash_thermal_state",
        "disk_used_bytes": "splash_disk_used_bytes",
        "disk_limit_bytes": "splash_disk_limit_bytes",
        "disk_written_day_bytes": "splash_disk_written_last_day_bytes",
        "disk_written_hour_bytes": "splash_disk_written_last_hour_bytes",
        "disk_read_bytes": "splash_disk_read_bytes_total",
        "volume_free_bytes": "splash_disk_volume_available_bytes",
        "gpu_healthy": "splash_metal_healthy",
        "gpu_failures": "splash_metal_failures_total",
        "slowest_tick_ms": "splash_loop_max_tick_milliseconds",
    }

    @classmethod
    async def installed_version(cls) -> str | None:
        """``splash --version``'s release; where it is not installed (a
        container: it runs on the host), what its host side said; None
        where neither says, or the binary not in time."""
        quiet = asyncio.subprocess.DEVNULL
        try:
            run = await asyncio.create_subprocess_exec(
                "splash", "--version", stdin=quiet, stdout=PIPE, stderr=quiet
            )
            async with asyncio.timeout(5):
                said, _ = await run.communicate()
        except FileNotFoundError:
            return await super().installed_version()
        except (OSError, TimeoutError):
            return None
        if run.returncode:
            return None
        return said.decode().removeprefix("Splash").strip() or None

    @classmethod
    def library(cls) -> ModelLibrary:
        return SplashLibrary()

    @classmethod
    def starts_on(cls, model: str) -> bool:
        """A Hugging Face ``owner/repo[:variant]``, downloaded first."""
        return MODEL_ID.fullmatch(model) is not None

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
        """Its one model warmed or freed. It has no load: a one-token
        completion brings released weights back (as the next turn would,
        without that turn's wait). Unload is its own release, now rather
        than after ``--idle-release``; it refuses (409) while serving."""
        if action == "unload":
            await self._post("/v1/memory/release", {}, 30.0)
            return
        warm = {"model": model_name, "prompt": " ", "max_tokens": 1}
        await self._post("/v1/completions", warm, WARM_SECONDS)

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
            can_load_unload=True,
        )
