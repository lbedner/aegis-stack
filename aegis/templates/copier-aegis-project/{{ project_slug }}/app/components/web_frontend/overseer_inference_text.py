"""The app's text engine's page under Overseer > Inference (Ollama, or
llama.cpp): its Overview (what it holds in memory and how much, where the
app reaches it), Models (every model it has, with load and unload) and
Activity (``_activity_rows``). Each render reads the
inference sampler's last reading (``app.core.series``), taken once a second
for every viewer while one looks, rather than the last health poll.

A load or unload runs in the background (a large model takes a while to
load) and the Models table streams over SSE while the page is open, so a
row goes Idle, Loading..., Loaded, or says the load failed.
"""

import asyncio
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from app.components.inference import (
    get_inference_engine,
    inference_engine_class,
    metrics,
    sampler,
)
from app.components.inference import library as model_library
from app.components.inference import overview as engines
from app.components.inference.activity import get_inference_activity
from app.components.inference.engine import BaseInferenceEngine, InferenceServerStatus
from app.components.inference.formatting import format_quantization
from app.components.inference.library import Shelf
from app.components.inference.metrics import EngineMetrics
from app.components.inference.restart import switchable
from app.core import discovery, series
from app.core.concurrency import background
from app.core.formatting import format_bytes, format_duration_ms, format_relative_time
from app.core.log import logger
from app.core.model_picker import format_context_window

from . import overseer_inference_library as library_page
from .overseer_live import LiveBlock, ServerPage
from .overseer_nav import SectionRequest
from .rendering import status_cell

# The engine's own figures, where it gives any (``METRICS``): a tab of
# their own, as the Server's Performance.
PERFORMANCE = ("performance", "Performance")


def tabs(engine: type[BaseInferenceEngine]) -> dict[str, str]:
    """The text engine's tabs: Performance only where it gives metrics."""
    found = {"overview": "Overview", "models": "Models", "activity": "Activity"}
    return found | (dict([PERFORMANCE]) if engine.METRICS else {})


TABS = tabs(inference_engine_class())
PARTIALS = "/partials/overseer/inference"
# Capabilities worth a word in the Models table; ``completion`` is on every
# generative model, so it separates nothing.
CAPABILITIES = ("tools", "vision", "thinking", "embedding")
EVENT_TONES = {"loaded": "ok", "unloaded": "warn", "evicted": "muted"}
ACTIVITY_ROWS = 50  # rows on the Activity tab, turns and model moves together
IN_FLIGHT = {"load": "Loading...", "unload": "Unloading..."}
FAILED = {"load": "Load failed", "unload": "Unload failed"}

MODELS_EVENTS = f"{PARTIALS}/models/events"
MODELS_EVENT = "inference-models"
MODELS_TEMPLATE = "pages/overseer/inference/_models_table.html"
MODELS_LIVE = LiveBlock(MODELS_EVENTS, MODELS_EVENT, MODELS_TEMPLATE)
ACTIVITY_EVENTS = f"{PARTIALS}/activity/events"
ACTIVITY_EVENT = "inference-activity"
ACTIVITY_BODY = "pages/overseer/inference/_text_activity_body.html"
OVERVIEW_EVENTS = f"{PARTIALS}/overview/events"
OVERVIEW_EVENT = "inference-overview"
OVERVIEW_BODY = "pages/overseer/inference/_text_overview_body.html"
# Where a restart engine's next model is selected (``RESTARTS``), with the
# AI service's selection: its host side restarts it there.
SELECTION_PATH = "/selection"
# The inference sampler's tick: every viewer reads its one reading.
MODELS_INTERVAL_SECONDS = series.TICK_SECONDS

# The engine's own figures (``EngineMetrics``), where it gives any: the
# Performance tab's live block, its charts the sampler's.
METRICS_EVENTS = f"{PARTIALS}/metrics/events"
METRICS_EVENT = "inference-metrics"
METRICS_BODY = "pages/overseer/inference/_text_metrics.html"
METRICS_WINDOWS = series.windows(sampler.METRICS)

# ponytail: process-local, so a second web worker does not see another's
# in-flight load; move to Redis if the web tier runs more than one process.
# model -> the action running on it, and the action that last failed.
_moving: dict[str, str] = {}
_failed: dict[str, str] = {}


async def _finish(action: str, model: str) -> None:
    try:
        done = await get_inference_engine().move(action, model)
    except Exception as exc:  # noqa: BLE001 - shown on the row, logged here
        logger.warning(
            "inference.action_failed", action=action, model=model, error=str(exc)
        )
        done = False
    finally:
        _moving.pop(model, None)
    if not done:
        _failed[model] = action


def moving(model: str) -> bool:
    return model in _moving


def start(action: str, model: str) -> asyncio.Task[None]:
    """Run ``action`` on ``model`` in the background; the table shows it."""
    _moving[model] = action
    _failed.pop(model, None)
    return background(_finish(action, model))


def where(url: str, available: bool) -> list[tuple[str, str]]:
    """A server's address and whether it answered, as facts."""
    return [("URL", url), ("Status", engines.STATES[available])]


async def _overview(server: InferenceServerStatus, base_url: str) -> dict[str, Any]:
    """What it holds and the memory it takes (``inference.overview``'s row,
    as the engines overview shows it), and where the app reaches it."""
    row = await engines.contained(engines.text_row(server, base_url))
    return {
        "figures": [
            {"label": "Memory", "value": engines.memory_said(row)},
            {"label": "Version", "value": server.version or "-"},
        ],
        "loaded": [engines.loaded_said(m) for m in row.loaded],
        "server": where(base_url, server.available),
    }


def metrics_view(m: EngineMetrics) -> dict[str, Any]:
    """The Performance tab's live block (``METRICS_BODY``): whether it is
    OK, then four figures flagged where they are not (``metrics.glance``),
    over its charts; every counter is ``inference metrics``'."""
    (tone, says), figures = metrics.glance(m)
    return {"verdict": {"tone": tone, "says": says}, "glance": figures}


METRICS_PAGE = ServerPage(
    sampler.ENGINE_METRICS,
    sampler.METRICS_CHARTS,
    METRICS_EVENT,
    METRICS_BODY,
    METRICS_EVENTS,
    METRICS_WINDOWS,
    metrics_view,
)
metrics_events = METRICS_PAGE.stream


def _state(name: str, warm: dict[str, float]) -> dict[str, str]:
    if name in _moving:
        return status_cell(IN_FLIGHT[_moving[name]], "accent")
    if name in _failed:
        return status_cell(FAILED[_failed[name]], "error")
    if name in warm:
        gb = warm[name]  # 0 where the engine does not report its VRAM
        return status_cell(f"Loaded, {gb:.1f} GB" if gb else "Loaded", "ok")
    return status_cell("Idle", "muted")


def _settle_failures(warm: dict[str, float]) -> None:
    """Drop a failure the server now contradicts: a timed-out load that
    finished anyway, or an unload another process completed."""
    for name, action in list(_failed.items()):
        if (action == "load") == (name in warm):
            del _failed[name]


def _build(details: Any) -> str:
    """What a model is: its size and quantization, else its format (an MLX
    model reports neither)."""
    parts = (details.parameter_size, format_quantization(details.quantization_level))
    return ", ".join(p for p in parts if p and p != "—") or details.format or "-"


def model_rows(server: InferenceServerStatus) -> list[dict[str, Any]]:
    warm = {m.name: m.size_vram_gb for m in server.running_models}
    _settle_failures(warm)
    return [
        {
            "model": m.name,
            "build": _build(m.details),
            "context": format_context_window(m.details.context_length) or "-",
            "tokens": m.details.context_length,
            "can": ", ".join(c for c in CAPABILITIES if c in (m.capabilities or ()))
            or "-",
            "size": f"{m.size_gb:.1f} GB" if m.size else "-",
            "bytes": m.size,
            "modified_at": m.modified_at,
            "modified": format_relative_time(m.modified_at),
            "state": _state(m.name, warm),
            "loaded": m.name in warm,
            "moving": m.name in _moving,
        }
        for m in server.installed_models
    ]


def _reach(server: InferenceServerStatus, base_url: str) -> dict[str, Any]:
    """Where nothing answered, and which engine, for ``_unreachable.html``."""
    return {
        "unreachable": None if server.available else base_url,
        "engine": inference_engine_class(),
    }


async def models_view() -> dict[str, Any]:
    """The Models table, as its stream sends it."""
    view = await _models_view(await library_shelf())
    await library_page.mark(view.get("library", []))
    return view


async def _models_view(shelf: Shelf | None) -> dict[str, Any]:
    """The Models table's context: the server as it is now, plus what this
    process has in flight; an engine with a library (``inference.library``)
    has its machine's models in place of the ones it serves."""
    server, base_url = await series.reading(sampler.SAMPLER)
    engine, served = inference_engine_class(), model_rows(server)
    view = {
        "engine": engine,
        "partials": PARTIALS,
        "can_move": server.can_load_unload,
    }
    if shelf is None:
        off = [model_library.not_running(engine)] if engine.library() else []
        return view | _reach(server, base_url) | {"models": served, "library_off": off}
    return view | {
        "library": library_page.held_rows(shelf, served),
        "library_errors": library_page.errors(shelf),
        "library_free": format_bytes(shelf.free),
        "usable": switchable(engine),
        "selection_path": SELECTION_PATH,
        "confirm_path": library_page.CONFIRM,
    }


async def library_shelf() -> Shelf | None:
    """The engine's library as its host side last said it, where it has one
    that is running. Read each time, never kept: a small file here, whose
    age is how one that stopped is told."""
    engine = inference_engine_class()
    return await model_library.read(engine) if engine.library() else None


async def _models(req: SectionRequest) -> dict[str, Any]:
    """The Models tab: the live table, and under it the models to get."""
    shelf = await library_shelf()
    view: dict[str, Any] = await _models_view(shelf) | {"live_block": MODELS_LIVE}
    if shelf is None:
        return view
    query = req.query.get("q", "").strip()
    offers = await library_page.offers_view(
        inference_engine_class(), shelf, query, req.query
    )
    await library_page.mark([*view["library"], *offers["offers"]])
    return view | offers | {"library_url": req.path, "fills": True}


async def _turns(engine: str) -> Sequence[Any]:
    """The newest turns ``engine`` served, as ``recent_usage`` rows from the
    AI service's ledger; none without one (an AI service kept in memory).
    No engine pushes events, so the app's own record is what it answered."""
    if not discovery.present("app.services.ai.models.llm"):
        return []
    from app.core.db import get_async_session
    from app.services.ai.service import recent_usage

    async with get_async_session(read_only=True) as db:
        return await recent_usage(db, limit=ACTIVITY_ROWS, engine=engine)


def _turn(r: Any) -> tuple[datetime, dict[str, Any]]:
    secs = f", {format_duration_ms(r.duration_ms)}" if r.duration_ms else ""
    return r.timestamp, {
        "model": r.model_id,
        "event": status_cell("Turn", "accent")
        if r.success
        else status_cell("Failed", "error"),
        "detail": f"{r.input_tokens:,} / {r.output_tokens:,} tokens{secs}",
        "by": r.action,
        "when": format_relative_time(r.timestamp),
    }


def _moved(e: Any) -> tuple[datetime, dict[str, Any]]:
    return e.timestamp, {
        "model": e.model,
        "event": status_cell(e.action.capitalize(), EVENT_TONES[e.action]),
        "detail": f"{e.vram_gb:.1f} GB" if e.vram_gb else "-",
        "by": "Server" if e.detected else "This app",
        "when": format_relative_time(e.timestamp),
    }


async def _activity_rows() -> list[dict[str, Any]]:
    """What the engine served and what moved in its memory, newest first."""
    rows = [_moved(e) for e in get_inference_activity().events()]
    rows += [_turn(r) for r in await _turns(inference_engine_class().NAME)]
    rows.sort(key=lambda row: row[0], reverse=True)
    return [row for _, row in rows[:ACTIVITY_ROWS]]


async def overview_view() -> dict[str, Any]:
    """The Overview's body (``OVERVIEW_BODY``): the samplers' last readings
    of what it holds and its own figures."""
    metered = bool(inference_engine_class().METRICS)
    (server, base_url), found = await asyncio.gather(
        series.reading(sampler.SAMPLER),
        # Kept by its own sampler; a view never reads the engine for it.
        series.current(sampler.ENGINE_METRICS, fill=False)
        if metered
        else asyncio.sleep(0, None),
    )
    figures = metrics.headline(found) if found else []
    overview = await _overview(server, base_url)
    return _reach(server, base_url) | overview | {"metric_figures": figures}


async def _performance(req: SectionRequest) -> dict[str, Any]:
    """Its live figures and charts, or why there are none yet."""
    found = await series.reading(sampler.ENGINE_METRICS)
    if found is None:
        return {"unmetered": metrics.NONE.format(engine=inference_engine_class().LABEL)}
    return await METRICS_PAGE.overview(found, req.query.get("window"))


async def activity_view() -> dict[str, Any]:
    """The Activity body (``ACTIVITY_BODY``): turns it served and models
    moving, newest first."""
    return {"events": await _activity_rows()}


models_events = MODELS_LIVE.stream(models_view, MODELS_INTERVAL_SECONDS)
OVERVIEW_LIVE = LiveBlock(OVERVIEW_EVENTS, OVERVIEW_EVENT, OVERVIEW_BODY)
overview_events = OVERVIEW_LIVE.stream(overview_view, MODELS_INTERVAL_SECONDS)
ACTIVITY_LIVE = LiveBlock(ACTIVITY_EVENTS, ACTIVITY_EVENT, ACTIVITY_BODY)
activity_events = ACTIVITY_LIVE.stream(activity_view, MODELS_INTERVAL_SECONDS)


async def context(tab: str, req: SectionRequest) -> dict[str, Any]:
    """What the named tab's template needs; with no chat model server,
    how to add one (``_engine.html``'s ``unset``)."""
    if not inference_engine_class().SERVES:
        return {"unset": engines.text_unset()}
    if tab == "activity":
        return await activity_view() | {"live_block": ACTIVITY_LIVE}
    if tab == "models":
        return await _models(req)
    if tab == PERFORMANCE[0]:
        return await _performance(req)
    return await overview_view() | {"live_block": OVERVIEW_LIVE}
