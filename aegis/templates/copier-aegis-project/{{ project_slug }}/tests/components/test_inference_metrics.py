"""An engine's own ``/metrics`` read into one shape
(``app.components.inference.metrics``), each engine from the names it
writes: Splash's and llama.cpp's as they serve them (``tests/_fake_*``)."""

from collections.abc import Callable

import httpx
import pytest

from app.components.inference import ENGINES, sampler
from app.components.inference.metrics import EngineMetrics, parse, state
from tests import _fake_llamacpp, _fake_ollama, _fake_splash
from tests._fake_ollama import down, metered, serving
from tests._fake_ollama import engine as _engine


def test_each_series_is_kept_by_its_name_as_written() -> None:
    """Labels and all; comments, a histogram's buckets and NaN are not
    readings."""
    found = parse(_fake_splash.METRICS + "splash_odd NaN\n")
    assert found["splash_decode_tokens_per_second"] == pytest.approx(131.3677408)
    assert found['splash_memory_pressure{state="warning"}'] == 0
    assert not [s for s in found if "_bucket" in s or s.startswith("#")]
    assert "splash_odd" not in found


def test_a_state_gauge_is_the_state_at_one() -> None:
    found = parse(_fake_splash.METRICS)
    assert state(found, "splash_memory_pressure") == "normal"
    assert state(found, "splash_thermal_state") == "nominal"
    assert state(found, "splash_nothing") is None


async def test_splash_reads_how_fast_how_cached_and_how_well() -> None:
    reading = await _engine("splash", serving(_fake_splash.ROUTES)).metrics()

    assert reading is not None
    assert reading.writing_tokens_per_second == pytest.approx(131.37, abs=0.01)
    assert reading.first_token_p95_ms == pytest.approx(11143.8, abs=0.1)
    assert reading.cache_hit_ratio == pytest.approx(0.947, abs=0.001)
    assert reading.draft_acceptance_ratio == pytest.approx(0.395, abs=0.001)
    assert reading.requests_cancelled == 10
    assert reading.memory_pressure == "normal"
    assert reading.thermal_state == "nominal"
    assert reading.gpu_healthy is True
    # Every series it gave, for the page's full table.
    assert len(reading.every) == len(parse(_fake_splash.METRICS))
    # Each name it maps is one it writes: none read as missing by a typo.
    said = reading.model_dump(mode="json")
    assert [f for f in ENGINES["splash"].METRICS if f not in said] == []


async def test_llamacpp_reads_what_it_reports_and_leaves_out_the_rest() -> None:
    reading = await _engine("llamacpp", serving(_fake_llamacpp.ROUTES)).metrics()

    assert reading is not None
    assert reading.reading_tokens_per_second == pytest.approx(57.4952)
    assert reading.processing == 0
    said = reading.model_dump(mode="json")
    # No ratio of its own: from its counts.
    assert reading.cache_hit_ratio == pytest.approx(
        reading.cache_reused_tokens / reading.cache_prompt_tokens
    )
    assert "memory_pressure" not in said


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        pytest.param("ollama", serving(_fake_ollama.ROUTES), id="maps-none"),
        pytest.param("splash", down, id="down"),
    ],
)
async def test_an_engine_without_metrics_has_none(
    name: str, answer: Callable[[httpx.Request], httpx.Response]
) -> None:
    assert await _engine(name, answer).metrics() is None


async def test_the_sampler_charts_its_gauges_and_keeps_the_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Once a tick: its counters and the gauges the Text tab charts, as
    ``<engine>:<figure>``; the reading whole for the page."""
    from app.core import series

    metered(monkeypatch, "splash", _fake_splash.ROUTES)

    async def first(name: str) -> None:
        return None

    monkeypatch.setattr(series, "latest", first)

    found = await sampler.read_metrics()

    assert found.latest is not None
    assert found.latest.requests_completed == 101
    assert found.values["Splash:decode_tokens"] == 1465
    # The first reading has nothing before it to say a speed over.
    assert "Splash:writing_tokens_per_second" not in found.values


async def test_an_engine_without_metrics_samples_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metered(monkeypatch, "ollama", _fake_ollama.ROUTES)

    found = await sampler.read_metrics()

    assert (found.values, found.latest) == ({}, None)


def test_every_series_reads_as_written_counts_in_full() -> None:
    """A count is a whole number with commas, never 3.86181e+06."""
    from app.components.inference.metrics import EngineMetrics, every
    from app.components.inference.splash import SplashEngine

    said = dict(every(EngineMetrics.read(_fake_splash.METRICS, SplashEngine.METRICS)))

    assert said["splash_cache_prompt_tokens_total"] == "3,861,807"
    assert said["splash_cache_token_hit_ratio"] == "0.94737"


def _splash(**counts: object) -> EngineMetrics:
    """Splash's reading, its counters moved to ``counts``."""
    from app.components.inference.splash import SplashEngine

    found = EngineMetrics.read(_fake_splash.METRICS, SplashEngine.METRICS)
    return found.model_copy(update=counts)


def test_its_counters_are_read_in_seconds() -> None:
    """Splash counts milliseconds, llama.cpp seconds: one unit here."""
    found = _splash()

    assert found.decode_tokens == 1465
    assert found.decode_seconds == pytest.approx(11.152, abs=0.001)
    assert found.decode_tokens / found.decode_seconds == pytest.approx(
        found.writing_tokens_per_second, abs=0.1
    )


def test_recent_figures_are_what_moved_between_two_readings() -> None:
    """How fast it wrote between them, not since it started; nothing ran
    (or it restarted) is no figure, not its lifetime average."""
    from app.components.inference.metrics import over

    first = _splash()
    later = _splash(decode_tokens=1465 + 500, decode_seconds=11.152 + 2.5)

    moved = over(first, later)
    assert moved["writing_tokens_per_second"] == pytest.approx(200, rel=1e-3)
    assert moved["reading_tokens_per_second"] is None  # read nothing new
    assert over(later, first)["writing_tokens_per_second"] is None  # restarted


def test_the_headline_says_recent_or_idle_and_since_start_otherwise() -> None:
    from app.components.inference.metrics import headline

    def said(found: EngineMetrics) -> dict[str, tuple[str | None, str | None]]:
        return {f["label"] or "": (f["value"], f["caption"]) for f in headline(found)}

    lifetime = said(_splash())
    recent = said(
        _splash(
            lately={
                "writing_tokens_per_second": 200.0,
                "reading_tokens_per_second": None,
            }
        )
    )

    assert lifetime["Writing"] == ("131 tok/s", "since start")
    assert recent["Writing"] == ("200 tok/s", "the last 5 minutes")
    assert recent["Reading"] == ("idle", "the last 5 minutes")


async def test_the_sampler_charts_the_speed_since_its_last_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each tick's chart point is what moved since the tick before; a tick
    where nothing ran charts no speed."""
    from app.core import series

    metered(monkeypatch, "splash", _fake_splash.ROUTES)
    before = _splash(decode_tokens=1465 - 262, decode_seconds=11.152 - 1.0)

    async def last(name: str) -> object:
        return before

    monkeypatch.setattr(series, "latest", last)

    found = await sampler.read_metrics()

    assert found.values["Splash:writing_tokens_per_second"] == pytest.approx(
        262, abs=0.5
    )
    assert "Splash:reading_tokens_per_second" not in found.values
    assert found.values["Splash:decode_tokens"] == 1465


@pytest.mark.parametrize(
    ("change", "recent", "tone", "says"),
    [
        ({}, {}, "ok", "Healthy"),
        ({"memory_pressure": "warning"}, {}, "warn", "Memory pressure"),
        ({"gpu_healthy": False}, {}, "error", "GPU failing"),
        ({"queued": 3}, {}, "warn", "3 waiting"),
        ({}, {"failed": 2}, "error", "2 requests failed lately"),
    ],
)
def test_the_glance_says_whether_it_is_ok(
    change: dict[str, object], recent: dict[str, float], tone: str, says: str
) -> None:
    """One verdict first: healthy, or what is wrong, at its worst tone."""
    from app.components.inference.metrics import glance

    verdict, _ = glance(_splash(**change, lately=recent))

    assert verdict == (tone, says)


def test_the_glance_flags_slow_writing_and_a_cache_that_misses() -> None:
    """Writing lately against its usual (since it started); cache hits
    lately; memory against its limit."""
    from app.components.inference.metrics import glance

    _, fast = glance(
        _splash(lately={"writing_tokens_per_second": 200.0, "cache_hit_ratio": 0.9})
    )
    _, slow = glance(
        _splash(lately={"writing_tokens_per_second": 50.0, "cache_hit_ratio": 0.2})
    )
    by = {f["label"]: f for f in fast}
    lagging = {f["label"]: f for f in slow}

    assert list(by) == ["Writing", "First word", "Cache hits", "Memory"]
    assert (by["Writing"]["value"], by["Writing"]["caption"]) == (
        "200 tok/s",
        "usually 131",
    )
    assert by["Writing"]["tone"] is None and lagging["Writing"]["tone"] == "warn"
    assert lagging["Cache hits"]["tone"] == "warn"
    assert by["Memory"]["value"] == "21.8 GB of 36.4 GB"


async def test_the_reading_carries_its_rates_over_the_last_few_minutes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Worked out once a tick from the counters kept at the window's start,
    so every viewer reads them with the reading; failures counted too."""
    from app.core import series

    metered(monkeypatch, "splash", _fake_splash.ROUTES)
    kept = {
        "decode_tokens": [(0.0, 965.0), (1.0, 1200.0)],
        "decode_seconds": [(0.0, 11.152 - 2.5), (1.0, 10.0)],
        "requests_failed": [(0.0, -2.0)],
    }

    async def read(prefix: str, window: float, **_: object) -> object:
        assert prefix == f"{sampler.METRICS}:Splash:"
        return kept

    async def none(name: str) -> None:
        return None

    monkeypatch.setattr(series, "read", read)
    monkeypatch.setattr(series, "latest", none)

    found = await sampler.read_metrics()

    assert found.latest is not None and found.latest.lately is not None
    lately = found.latest.lately
    assert lately["writing_tokens_per_second"] == pytest.approx(200, rel=1e-3)
    assert lately["reading_tokens_per_second"] is None
    assert lately["failed"] == pytest.approx(2)
