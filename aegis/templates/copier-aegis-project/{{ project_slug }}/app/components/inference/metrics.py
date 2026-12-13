"""An engine's own ``/metrics`` (Prometheus text) read into one shape
(``EngineMetrics``): how fast it writes and reads, its prompt cache and
drafts, its requests and queue, its memory and disk, and whether its GPU is
well. Each engine maps the fields it reports to the names it writes
(``BaseInferenceEngine.METRICS``); a field it does not report is left out.
Every series it gave is kept as well (``every``), for ``inference metrics
--all`` and the API.
"""

from collections.abc import Callable, Mapping
import re
from typing import Any

from pydantic import BaseModel, model_validator

from app.core.figures import FIGURES, absent
from app.core.formatting import format_bytes, format_percentage
from app.core.series import phrase

# A series line: its name with any labels, then its value.
_SERIES = re.compile(r"^([A-Za-z_:][\w:]*(?:\{[^}]*\})?)\s+(\S+)")
_STATE = re.compile(r'state="([^"]+)"')
# A series an engine writes, alone or with what it is multiplied by into
# this model's unit (Splash counts milliseconds, the model seconds).
Series = str | tuple[str, float]
# Each rate and the two counts it is one over the other of: since it
# started where its engine gives only the counts, and over a window
# (``over``) for what it is doing lately.
RATES = {
    "writing_tokens_per_second": ("decode_tokens", "decode_seconds"),
    "reading_tokens_per_second": ("prefill_tokens", "prefill_seconds"),
    "draft_acceptance_ratio": ("accepted_draft_tokens", "drafted_tokens"),
    "cache_hit_ratio": ("cache_reused_tokens", "cache_prompt_tokens"),
}
# Requests that went wrong: counted over the window too (``recent``'s
# ``failed``), since a failure long ago says nothing about now.
FAILURES = ("requests_failed", "requests_timed_out")
COUNTERS = (
    tuple(sorted({count for pair in RATES.values() for count in pair})) + FAILURES
)
# Below these it is flagged: writing at this share of its usual speed,
# cache hits lately, memory held of its limit.
SLOW, MISSING, FULL = 0.7, 0.5, 0.9
# How far back the Overview's recent figures look.
RECENT_SECONDS = 300
# Where the text engine gives none, or did not answer (the API's 404, the
# CLI's line).
NONE = (
    "{engine} gave no metrics: Splash serves them, and llama.cpp started "
    "with --metrics; check that it is running."
)


def parse(text: str) -> dict[str, float]:
    """Each series in Prometheus text and its value, by its name as written
    (labels and all); comments, a histogram's buckets and NaN left out."""
    found: dict[str, float] = {}
    for line in text.splitlines():
        if not (m := _SERIES.match(line)) or "_bucket{" in m[1]:
            continue
        try:
            value = float(m[2])
        except ValueError:
            continue
        if value == value:  # not NaN
            found[m[1]] = value
    return found


def state(found: dict[str, float], name: str) -> str | None:
    """The state a ``{state="..."}`` gauge is in: the one at 1."""
    for series, value in found.items():
        if series.startswith(f"{name}{{") and value == 1:
            if m := _STATE.search(series):
                return m[1]
    return None


class EngineMetrics(BaseModel):
    """An engine's own figures now, each where it reports it."""

    model_config = FIGURES

    # How fast it writes (decodes) and reads (prefills) a prompt.
    writing_tokens_per_second: float | None = absent()
    reading_tokens_per_second: float | None = absent()
    first_token_p50_ms: float | None = absent()
    first_token_p95_ms: float | None = absent()
    between_tokens_p50_ms: float | None = absent()
    between_tokens_p95_ms: float | None = absent()
    stall_p99_ms: float | None = absent()
    stall_max_ms: float | None = absent()
    # Its prompt cache: why a long chat stays fast.
    cache_hit_ratio: float | None = absent()
    cache_hits: float | None = absent()
    cache_misses: float | None = absent()
    cache_reused_tokens: float | None = absent()
    cache_prompt_tokens: float | None = absent()
    cache_disk_tokens: float | None = absent()
    # Tokens written and read, and the seconds spent on each, since it
    # started: what the speeds are, over any window.
    decode_tokens: float | None = absent()
    decode_seconds: float | None = absent()
    prefill_tokens: float | None = absent()
    prefill_seconds: float | None = absent()
    # Drafts (speculative decoding): how many tokens a draft guessed right.
    draft_acceptance_ratio: float | None = absent()
    drafted_tokens: float | None = absent()
    accepted_draft_tokens: float | None = absent()
    # Requests since it started, and what is in flight or waiting now.
    requests_submitted: float | None = absent()
    requests_completed: float | None = absent()
    requests_cancelled: float | None = absent()
    requests_timed_out: float | None = absent()
    requests_failed: float | None = absent()
    requests_refused: float | None = absent()
    processing: float | None = absent()
    queued: float | None = absent()
    oldest_wait_ms: float | None = absent()
    # Memory: what it holds, its peak, its cap, and how the machine is.
    memory_bytes: float | None = absent()
    memory_peak_bytes: float | None = absent()
    memory_limit_bytes: float | None = absent()
    kv_bytes: float | None = absent()
    saved_states: float | None = absent()
    denied_reservations: float | None = absent()
    memory_pressure: str | None = absent()
    thermal_state: str | None = absent()
    # Its cache on disk.
    disk_used_bytes: float | None = absent()
    disk_limit_bytes: float | None = absent()
    disk_written_day_bytes: float | None = absent()
    disk_written_hour_bytes: float | None = absent()
    disk_read_bytes: float | None = absent()
    volume_free_bytes: float | None = absent()
    # Whether it is well.
    gpu_healthy: bool | None = absent()
    gpu_failures: float | None = absent()
    slowest_tick_ms: float | None = absent()
    # Every series it gave, by its name as written.
    every: dict[str, float] = {}
    # Its rates over the last few minutes (``over``, ``RECENT_SECONDS``) and
    # its requests that failed in them (``failed``), worked out by its
    # sampler once a tick; none on a reading straight from the engine.
    lately: dict[str, float | None] | None = absent()

    @model_validator(mode="before")
    @classmethod
    def _ratios(cls, data: dict[str, Any]) -> dict[str, Any]:
        """A rate an engine counts toward but does not give (llama.cpp's),
        from its counts since it started."""
        for rate, (part, whole) in RATES.items():
            if data.get(rate) is None and data.get(whole):
                data[rate] = (data.get(part) or 0.0) / data[whole]
        return data

    @classmethod
    def read(cls, text: str, names: dict[str, Series]) -> "EngineMetrics":
        """``text`` as an engine writing ``names`` (field: its series): a
        text field is the state its gauge is in, the rest its value."""
        found = parse(text)
        mapped: dict[str, Any] = {}
        for field, name in names.items():
            series, scale = (name, 1.0) if isinstance(name, str) else name
            if cls.model_fields[field].annotation == str | None:
                mapped[field] = state(found, series)
            elif (value := found.get(series)) is not None:
                mapped[field] = value * scale
        return cls.model_validate(mapped | {"every": found})


def over(
    first: Mapping[str, Any] | EngineMetrics, last: Mapping[str, Any] | EngineMetrics
) -> dict[str, float | None]:
    """Each rate (``RATES``) over what its counts moved from ``first`` to
    ``last``: how fast it wrote between them, not since it started. None
    where nothing ran (or it restarted between them)."""
    a, b = dict(first), dict(last)
    moved: dict[str, float | None] = {}
    for rate, (part, whole) in RATES.items():
        counts = (a.get(part), b.get(part), a.get(whole), b.get(whole))
        if any(c is None for c in counts):
            moved[rate] = None
            continue
        p0, p1, w0, w1 = counts
        moved[rate] = (p1 - p0) / (w1 - w0) if w1 > w0 and p1 >= p0 else None
    return moved


def _n(value: float | None, unit: str = "", digits: int = 0) -> str | None:
    return None if value is None else f"{value:,.{digits}f}{unit}"


def _pct(ratio: float | None) -> str | None:
    return None if ratio is None else format_percentage(ratio * 100)


def _b(value: float | None) -> str | None:
    return None if value is None else format_bytes(value)


def _of(part: str | None, whole: str | None) -> str | None:
    return part if part is None or whole is None else f"{part} of {whole}"


# A ``stats_strip`` cell: label, value, caption and, where flagged, tone.
Figure = dict[str, str | None]


def _cell(
    label: str, value: str | None, caption: str | None, tone: str | None = None
) -> Figure:
    return {"label": label, "value": value, "caption": caption, "tone": tone}


def _tok_s(value: float | None) -> str | None:
    return _n(value, " tok/s")


def headline(m: EngineMetrics) -> list[Figure]:
    """The figures that say most at a glance, as ``stats_strip`` cells; one
    the engine does not give is left out. Its rates lately (``lately``),
    "idle" where nothing ran; since it started on a reading with none."""
    lately = m.lately
    window = "since start" if lately is None else phrase(RECENT_SECONDS)

    def rate(field: str, say: Callable[[float | None], str | None]) -> str | None:
        if lately is None or getattr(m, field) is None:
            return say(getattr(m, field))
        return say(lately.get(field)) or "idle"

    figures: list[Figure] = [
        _cell("Writing", rate("writing_tokens_per_second", _tok_s), window),
        _cell("Reading", rate("reading_tokens_per_second", _tok_s), window),
        _cell("First word", _n(m.first_token_p50_ms, " ms"), "median"),
        _cell("Cache hits", rate("cache_hit_ratio", _pct), window),
        _cell("Drafts kept", rate("draft_acceptance_ratio", _pct), window),
        _cell("Waiting", _n(m.queued), f"{_n(m.processing) or 0} in flight"),
    ]
    return [f for f in figures if f["value"] is not None]


def cards(m: EngineMetrics) -> dict[str, list[tuple[str, str]]]:
    """Its figures by concern, as said: a fact the engine does not give is
    left out, and a concern with none."""
    found = {
        "Speed": [
            ("First word, p50", _n(m.first_token_p50_ms, " ms")),
            ("First word, p95", _n(m.first_token_p95_ms, " ms")),
            ("Between words, p50", _n(m.between_tokens_p50_ms, " ms", 1)),
            ("Between words, p95", _n(m.between_tokens_p95_ms, " ms", 1)),
            ("Stall, p99", _n(m.stall_p99_ms, " ms", 1)),
            ("Stall, longest", _n(m.stall_max_ms, " ms", 1)),
        ],
        "Prompt cache": [
            ("Hits", _n(m.cache_hits)),
            ("Cold misses", _n(m.cache_misses)),
            (
                "Tokens reused",
                _of(_n(m.cache_reused_tokens), _n(m.cache_prompt_tokens)),
            ),
            ("From disk", _n(m.cache_disk_tokens)),
            ("Drafted", _n(m.drafted_tokens)),
            ("Drafts kept", _n(m.accepted_draft_tokens)),
        ],
        "Requests": [
            ("Submitted", _n(m.requests_submitted)),
            ("Completed", _n(m.requests_completed)),
            ("Cancelled", _n(m.requests_cancelled)),
            ("Timed out", _n(m.requests_timed_out)),
            ("Failed", _n(m.requests_failed)),
            ("Refused", _n(m.requests_refused)),
            ("Oldest wait", _n(m.oldest_wait_ms, " ms")),
        ],
        "Memory": [
            ("Held", _of(_b(m.memory_bytes), _b(m.memory_limit_bytes))),
            ("Peak", _b(m.memory_peak_bytes)),
            ("KV cache", _b(m.kv_bytes)),
            ("Saved states", _n(m.saved_states)),
            ("Denied reservations", _n(m.denied_reservations)),
            ("Pressure", m.memory_pressure),
            ("Thermal", m.thermal_state),
        ],
        "Disk cache": [
            ("Used", _of(_b(m.disk_used_bytes), _b(m.disk_limit_bytes))),
            ("Written, last hour", _b(m.disk_written_hour_bytes)),
            ("Written, last day", _b(m.disk_written_day_bytes)),
            ("Read", _b(m.disk_read_bytes)),
            ("Volume free", _b(m.volume_free_bytes)),
        ],
        "Health": [
            (
                "GPU",
                None
                if m.gpu_healthy is None
                else ("Healthy" if m.gpu_healthy else "Failing"),
            ),
            ("GPU failures", _n(m.gpu_failures)),
            ("Slowest tick", _n(m.slowest_tick_ms, " ms")),
        ],
    }
    return {
        title: [(label, value) for label, value in rows if value is not None]
        for title, rows in found.items()
        if any(value is not None for _, value in rows)
    }


def every(m: EngineMetrics) -> list[tuple[str, str]]:
    """Every series it gave, by name, as said: a count in full, a ratio to
    five figures (``format_value``'s plain branch prints every digit)."""
    return [
        (name, f"{value:,.0f}" if value.is_integer() else f"{value:.5g}")
        for name, value in sorted(m.every.items())
    ]


def _verdict(m: EngineMetrics) -> tuple[str, str]:
    """Healthy, or what is wrong now, at the worst tone among them."""
    wrong: list[tuple[str, str]] = []
    if m.gpu_healthy is False:
        wrong.append(("error", "GPU failing"))
    if failed := (m.lately or {}).get("failed"):
        wrong.append(("error", f"{failed:,.0f} requests failed lately"))
    if m.memory_pressure in ("warning", "critical"):
        wrong.append(
            ("error" if m.memory_pressure == "critical" else "warn", "Memory pressure")
        )
    if m.thermal_state in ("serious", "critical"):
        wrong.append(("warn", "Running hot"))
    if m.queued:
        wrong.append(("warn", f"{m.queued:,.0f} waiting"))
    if not wrong:
        return "ok", "Healthy"
    tone = "error" if any(t == "error" for t, _ in wrong) else "warn"
    return tone, ", ".join(says for _, says in wrong)


def _below(value: float | None, floor: float | None) -> str | None:
    return "warn" if value is not None and floor is not None and value < floor else None


def glance(m: EngineMetrics) -> tuple[tuple[str, str], list[Figure]]:
    """What the Performance tab says first: whether it is OK, then whether
    it is fast lately (``headline``'s, against its usual), whether its cache
    is working, and whether it fits; each flagged (``tone``) where it is not."""
    lately = m.lately or {}
    said = {f["label"]: f for f in headline(m)}
    usual = m.writing_tokens_per_second
    held, limit = m.memory_bytes, m.memory_limit_bytes
    full = held is not None and limit and held / limit > FULL
    p95 = m.first_token_p95_ms
    figures = [
        said.get("Writing", {})
        | {
            "caption": f"usually {_n(usual)}" if usual else None,
            "tone": _below(
                lately.get("writing_tokens_per_second"), usual and usual * SLOW
            ),
        },
        said.get("First word", {}) | {"caption": p95 and f"p95 {_n(p95, ' ms')}"},
        said.get("Cache hits", {})
        | {"tone": _below(lately.get("cache_hit_ratio"), MISSING)},
        _cell(
            "Memory",
            _of(_b(held), _b(limit)),
            m.memory_pressure and f"pressure {m.memory_pressure}",
            "warn" if full else None,
        ),
    ]
    return _verdict(m), [f for f in figures if f.get("value") is not None]
