"""Tests for the ephemeral Ollama model activity tracker."""

from typing import Any

import httpx
import pytest

from app.components.inference import sampler
from app.components.inference.activity import (
    ActivityTracker,
    get_inference_activity,
)
from app.components.inference.engine import InferenceServerStatus, NoEngine
from app.components.inference.ollama import OllamaEngine
from app.core import hearing_server, mlx_audio_server, series, speech_server
from app.core.config import settings
from app.core.speech_server import SpeechServerReading
from app.services.system.health_inference import check_inference_health
from app.services.system.models import ComponentStatusType
from tests._fake_ollama import (
    HEARING_READY,
    HEARING_URL,
    ROUTES,
    RUNNING,
    SERVING,
    SPEECH_DOWN,
    SPEECH_READY,
    SPEECH_URL,
    FakeClient,
    down,
    hearing,
    no_chat,
    read_as,
    serve,
    serving,
)
from tests._speech_server import HALFWAY, HALFWAY_SAID, PARAKEET


class TestActivityTracker:
    """Diff/record behavior of the in-memory activity tracker."""

    def test_first_observation_sets_baseline_without_events(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({"qwen2.5:7b": 4.2})

        assert tracker.events() == []

    def test_detected_load_records_event(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({})
        tracker.observe({"qwen2.5:7b": 4.2})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "loaded"
        assert events[0].model == "qwen2.5:7b"
        assert events[0].vram_gb == 4.2
        assert events[0].detected is True

    def test_eviction_records_event_with_last_known_vram(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({"qwen2.5:7b": 4.2})
        tracker.observe({})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "evicted"
        assert events[0].model == "qwen2.5:7b"
        assert events[0].vram_gb == 4.2
        assert events[0].detected is True

    def test_explicit_load_is_not_double_counted_and_backfills_vram(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({})
        tracker.record_loaded("qwen2.5:7b")
        tracker.observe({"qwen2.5:7b": 4.2})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "loaded"
        assert events[0].detected is False
        assert events[0].vram_gb == 4.2

    def test_explicit_unload_is_not_double_counted(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({"qwen2.5:7b": 4.2})
        tracker.record_unloaded("qwen2.5:7b")
        tracker.observe({})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "unloaded"
        assert events[0].detected is False
        assert events[0].vram_gb == 4.2

    def test_events_are_newest_first(self) -> None:
        tracker = ActivityTracker()
        tracker.observe({})
        tracker.observe({"a:1b": 1.0})
        tracker.observe({"a:1b": 1.0, "b:2b": 2.0})

        events = tracker.events()
        assert [e.model for e in events] == ["b:2b", "a:1b"]

    def test_stale_listing_after_explicit_unload_is_not_a_load(self) -> None:
        # Ollama's /api/ps keeps listing a model for a few seconds after an
        # unload request; that stale listing must not read as a fresh load
        # (which would then produce a phantom eviction on the next poll).
        tracker = ActivityTracker()
        tracker.observe({"qwen2.5:7b": 4.2})
        tracker.record_unloaded("qwen2.5:7b")
        tracker.observe({"qwen2.5:7b": 4.2})
        tracker.observe({})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "unloaded"

    def test_appearance_after_grace_expires_is_a_real_load(self) -> None:
        tracker = ActivityTracker(stale_grace_seconds=0.0)
        tracker.observe({"qwen2.5:7b": 4.2})
        tracker.record_unloaded("qwen2.5:7b")
        tracker.observe({"qwen2.5:7b": 4.2})

        events = tracker.events()
        assert len(events) == 2
        assert events[0].action == "loaded"
        assert events[0].detected is True

    def test_ps_lag_after_explicit_load_is_not_an_eviction(self) -> None:
        # The mirror race: right after an explicit load, a poll that does
        # not list the model yet must not read as an eviction.
        tracker = ActivityTracker()
        tracker.observe({})
        tracker.record_loaded("qwen2.5:7b")
        tracker.observe({})
        tracker.observe({"qwen2.5:7b": 4.2})

        events = tracker.events()
        assert len(events) == 1
        assert events[0].action == "loaded"
        assert events[0].vram_gb == 4.2

    def test_event_count_is_bounded(self) -> None:
        tracker = ActivityTracker(max_events=3)
        tracker.observe({})
        for i in range(5):
            tracker.observe({f"m{i}:1b": 1.0})
            tracker.observe({})

        assert len(tracker.events()) == 3

    def test_singleton_accessor_returns_same_instance(self) -> None:
        assert get_inference_activity() is get_inference_activity()


class TestModelMoves:
    """Load and unload go through one door, whoever asks (dashboard, page)."""

    async def test_an_action_reaches_its_call(self) -> None:
        calls: list[tuple[str, str]] = []

        class Recording(OllamaEngine):
            async def _move(self, action: str, model_name: str) -> None:
                calls.append((action, model_name))

        assert await Recording(base_url="http://x").move("load", "m") is True
        assert calls == [("load", "m")]


class TestServerStatusReads:
    """The status the inference sampler reads every tick while the page is
    watched: one connection and one ``/api/tags``, which also answers
    whether the server is there at all."""

    @staticmethod
    def _client(handle: Any) -> tuple[OllamaEngine, list[str], list[int]]:
        asked: list[str] = []
        opened: list[int] = []

        def record(request: httpx.Request) -> httpx.Response:
            asked.append(request.url.path)
            return handle(request)

        client = OllamaEngine(
            "http://ollama:11434", transport=httpx.MockTransport(record)
        )
        build = client._client

        def counted(timeout: float = OllamaEngine.TIMEOUT) -> httpx.AsyncClient:
            opened.append(1)
            return build(timeout)

        client._client = counted  # type: ignore[method-assign]
        return client, asked, opened

    async def test_one_connection_and_one_tags_read(self) -> None:
        client, asked, opened = self._client(serving(ROUTES))
        status = await client.get_server_status()
        assert status.available
        assert sorted(asked) == ["/api/ps", "/api/tags", "/api/version"]
        assert len(opened) == 1

    async def test_a_failed_tags_read_is_unavailable(self) -> None:
        client, asked, _ = self._client(down)
        assert not (await client.get_server_status()).available
        assert asked == ["/api/tags"]


class TestSampler:
    """The inference sampler is the one reader of Ollama: it notices model
    loads and evictions as it reads, and the Flet modal shows its last
    reading rather than polling the server itself."""

    @pytest.fixture(autouse=True)
    def fake_server(self, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        reads: list[int] = []

        class Counted(FakeClient):
            async def get_server_status(self) -> InferenceServerStatus:
                reads.append(1)
                return self.status

        serve(monkeypatch, Counted)
        return reads

    async def test_it_reads_each_loaded_models_memory(self) -> None:
        reading = await sampler.read()
        assert reading.values == {
            f"qwen2.5:7b:{series.MEMORY}": RUNNING.size,
            f"qwen2.5:7b:{series.VRAM}": RUNNING.size_vram,
        }
        assert reading.latest == (SERVING, "http://host.docker.internal:11434")

    async def test_a_model_that_appears_between_readings_is_a_load(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(FakeClient, "status", InferenceServerStatus(available=True))
        await sampler.read()
        monkeypatch.setattr(FakeClient, "status", SERVING)
        await sampler.read()
        (event,) = get_inference_activity().events()
        assert (event.action, event.model) == ("loaded", RUNNING.name)

    async def test_the_modal_status_is_the_samplers_reading(
        self, fake_server: list[int]
    ) -> None:
        first = await sampler.current_status()
        second = await sampler.current_status()
        assert first.status == ComponentStatusType.HEALTHY
        assert RUNNING.name in first.message and first == second
        assert len(fake_server) == 1


class TestSpeechServer:
    """The speech server's status in the inference health check."""

    @pytest.fixture(autouse=True)
    def ollama(self, monkeypatch: pytest.MonkeyPatch) -> None:
        serve(monkeypatch)
        monkeypatch.setattr(settings, "SPEECH_BASE_URL", SPEECH_URL)

    async def test_mlx_audio_down_beside_a_chat_server_is_its_own_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The component reads as its text engine (``inference_status``):
        a second speech server that is down shows under it, by name."""
        from tests._fake_ollama import MLX_AUDIO_DOWN

        read_as(monkeypatch, speech_server, SPEECH_READY)
        read_as(monkeypatch, mlx_audio_server, MLX_AUDIO_DOWN)

        status = await check_inference_health()

        found = status.sub_components[mlx_audio_server.SLUG]
        assert found.status == ComponentStatusType.UNHEALTHY
        assert found.message == "mlx-audio server not reachable"
        assert status.status == ComponentStatusType.HEALTHY  # the text engine's

    async def test_its_voices_are_in_the_inference_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        read_as(monkeypatch, speech_server, SPEECH_READY)

        status = await check_inference_health()

        speech = status.sub_components[speech_server.SLUG]
        assert status.name == "inference"
        assert status.message.startswith(RUNNING.name)
        assert speech.status == ComponentStatusType.HEALTHY
        assert "2 voices" in speech.message
        assert speech.metadata["base_url"] == SPEECH_URL

    async def test_one_that_does_not_answer_is_unhealthy(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        read_as(monkeypatch, speech_server, SPEECH_DOWN)

        speech = (await check_inference_health()).sub_components[speech_server.SLUG]

        assert speech.status == ComponentStatusType.UNHEALTHY

    async def test_it_is_carried_while_ollama_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class Failing(FakeClient):
            async def get_server_status(self) -> InferenceServerStatus:
                raise httpx.ReadError("/api/ps failed")

        serve(monkeypatch, Failing)
        read_as(monkeypatch, speech_server, SPEECH_READY)

        status = await check_inference_health()

        assert status.status == ComponentStatusType.UNHEALTHY
        assert (
            status.sub_components[OllamaEngine.NAME].status
            == ComponentStatusType.UNHEALTHY
        )
        assert (
            status.sub_components[speech_server.SLUG].status
            == ComponentStatusType.HEALTHY
        )

    async def test_without_an_address_there_is_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "SPEECH_BASE_URL", None)

        status = await check_inference_health()

        assert list(status.sub_components) == [OllamaEngine.NAME]

    async def test_each_engine_is_a_sub_component_named_for_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The check is the component's; each engine under it is named as
        its ``inference[...]`` is, and says what it holds."""
        read_as(monkeypatch, speech_server, SPEECH_READY)

        status = await check_inference_health()

        assert list(status.sub_components) == [OllamaEngine.NAME, speech_server.SLUG]
        engine = status.sub_components[OllamaEngine.NAME]
        assert engine.metadata["running_models"][0]["name"] == RUNNING.name
        assert status.status == engine.status

    async def test_the_check_reads_as_its_text_engine(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Every reader of the check (the status table, the diagram, the
        card) finds the text engine's version and models on the check itself."""
        read_as(monkeypatch, speech_server, SPEECH_READY)

        status = await check_inference_health()

        assert status.metadata == status.sub_components[OllamaEngine.NAME].metadata
        assert status.metadata["version"]

    async def test_the_check_carries_the_engines_own_figures(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Where the engine gives metrics, the sampler's last figures (not
        every series), so whoever reads the check (Illiana's health tool)
        sees what Overseer shows."""
        from tests import _fake_splash
        from tests._fake_ollama import metered

        read_as(monkeypatch, speech_server, SPEECH_READY)
        metered(monkeypatch, "splash", _fake_splash.ROUTES)
        await series.sample(sampler.ENGINE_METRICS)

        said = (await check_inference_health()).metadata["metrics"]

        assert said["cache_hit_ratio"] == pytest.approx(0.947, abs=0.001)
        assert "every" not in said

    async def test_an_engine_that_cannot_be_built_is_unhealthy_not_raised(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from app.components import inference

        def broken() -> None:
            raise RuntimeError("no engine")

        monkeypatch.setattr(inference, "get_inference_engine", broken)
        # The engine of the model picked, not .env's: under its own name
        # whether its check passes or fails.
        picked = inference.ENGINES["splash"]
        monkeypatch.setattr(inference, "inference_engine_class", lambda: picked)
        read_as(monkeypatch, speech_server, SPEECH_READY)

        status = await check_inference_health()

        engine = status.sub_components["splash"]
        assert engine.status == ComponentStatusType.UNHEALTHY
        assert speech_server.SLUG in status.sub_components


def test_the_inference_page_charts_come_with_the_component() -> None:
    """Ollama's host note and charts ship with the inference component and
    reach ``ui_runtime`` through the sampler registry, so a stack without
    inference carries none of them."""
    from app.services.system import ui_runtime

    if not ui_runtime.host_of("inference"):
        pytest.skip("no chat model server in this stack")
    assert ui_runtime.host_of("inference") is sampler.HOST
    assert [c.key for c in sampler.HOST.charts] == ["model-memory", "tokens", "latency"]
    assert ui_runtime.host_of("redis") is None

    async def test_after_its_own_action_the_modal_reads_now(
        self, fake_server: list[int]
    ) -> None:
        await sampler.current_status()
        await sampler.current_status(fresh=True)
        assert len(fake_server) == 2


class TestHearingServer:
    """The hearing server's status in the inference health check."""

    @pytest.fixture(autouse=True)
    def ollama(self, monkeypatch: pytest.MonkeyPatch) -> None:
        serve(monkeypatch)
        monkeypatch.setattr(settings, "SPEECH_BASE_URL", None)

    async def test_what_it_holds_is_in_the_inference_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        hearing(monkeypatch)

        status = await check_inference_health()

        heard = status.sub_components[hearing_server.SLUG]
        assert heard.status == ComponentStatusType.HEALTHY
        assert heard.metadata["base_url"] == HEARING_URL
        assert heard.metadata["loaded"] == HEARING_READY.loaded

    @pytest.mark.parametrize(
        ("reading", "expected"),
        [
            (
                dict(available=False, models=[], loaded=None),
                ComponentStatusType.UNHEALTHY,
            ),
            (dict(models=[], loaded=[]), ComponentStatusType.WARNING),
            (dict(loaded=[]), ComponentStatusType.INFO),
        ],
    )
    async def test_one_down_empty_or_idle_says_so(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reading: dict[str, Any],
        expected: ComponentStatusType,
    ) -> None:
        hearing(monkeypatch, HEARING_READY.model_copy(update=reading))

        heard = (await check_inference_health()).sub_components[hearing_server.SLUG]

        assert heard.status == expected

    @pytest.mark.parametrize(
        "reading",
        [dict(available=False, models=[], loaded=None), dict(models=[], loaded=[])],
    )
    async def test_one_fetching_its_model_says_that_and_how_far(
        self, monkeypatch: pytest.MonkeyPatch, reading: dict[str, Any]
    ) -> None:
        """Through a five-minute fetch it read "holds no models", the words
        for a server that never had one (2026-12-16); and speaches answers
        nothing at all while it fetches its first."""
        update = reading | {"fetching": {PARAKEET: HALFWAY}}
        hearing(monkeypatch, HEARING_READY.model_copy(update=update))

        heard = (await check_inference_health()).sub_components[hearing_server.SLUG]

        assert heard.status == ComponentStatusType.WARNING
        assert heard.message == (
            f"Hearing server is downloading its model ({HALFWAY_SAID})"
        )

    async def test_without_an_address_there_is_none(self) -> None:
        status = await check_inference_health()

        assert hearing_server.SLUG not in status.sub_components


class TestNoChatServer:
    """``inference[no_chat]``: the check is its other servers'."""

    @pytest.fixture(autouse=True)
    def none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        no_chat(monkeypatch)
        monkeypatch.setattr(settings, "SPEECH_BASE_URL", None)
        monkeypatch.setattr(settings, "HEARING_BASE_URL", None)

    async def test_alone_it_is_healthy_and_says_so(self) -> None:
        status = await check_inference_health()

        assert status.status == ComponentStatusType.HEALTHY
        assert status.message == NoEngine.LABEL
        assert status.sub_components == {}

    async def test_it_reads_as_its_other_servers_together(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def read(url: str) -> SpeechServerReading:
            return SPEECH_DOWN

        monkeypatch.setattr(settings, "SPEECH_BASE_URL", SPEECH_URL)
        monkeypatch.setattr(speech_server, "read", read)

        status = await check_inference_health()

        assert status.status == ComponentStatusType.UNHEALTHY
        assert list(status.sub_components) == [speech_server.SLUG]
        assert status.message == status.sub_components[speech_server.SLUG].message

    async def test_the_modal_status_is_not_an_unreachable_server(self) -> None:
        status = await sampler.current_status(fresh=True)

        assert status.status == ComponentStatusType.HEALTHY

    @pytest.mark.parametrize(
        ("reading", "expected"),
        [
            ({}, ComponentStatusType.HEALTHY),
            (dict(models=[]), ComponentStatusType.WARNING),
            (dict(available=False, models=[]), ComponentStatusType.UNHEALTHY),
        ],
    )
    async def test_the_embeddings_server_is_in_the_check(
        self,
        monkeypatch: pytest.MonkeyPatch,
        reading: dict[str, Any],
        expected: ComponentStatusType,
    ) -> None:
        """RAG embeds through it: down, the component is not healthy."""
        from app.core import embeddings_server
        from tests._fake_ollama import EMBEDDINGS_READY, embedding

        embedding(monkeypatch, EMBEDDINGS_READY.model_copy(update=reading))

        status = await check_inference_health()

        assert status.sub_components[embeddings_server.SLUG].status == expected
        assert status.status == expected

    @pytest.mark.parametrize(
        ("down", "expected", "said"),
        [
            (False, ComponentStatusType.HEALTHY, "mlx-audio • Qwen3-TTS-0.6B"),
            (True, ComponentStatusType.UNHEALTHY, "mlx-audio server not reachable"),
        ],
    )
    async def test_mlx_audio_is_in_the_check(
        self,
        monkeypatch: pytest.MonkeyPatch,
        down: bool,
        expected: ComponentStatusType,
        said: str,
    ) -> None:
        """A voice speaks through it: down, its check says which server,
        and with no chat model server the component reads as it does."""
        from tests._fake_ollama import MLX_AUDIO_DOWN, MLX_AUDIO_READY

        reading = MLX_AUDIO_DOWN if down else MLX_AUDIO_READY
        read_as(monkeypatch, mlx_audio_server, reading)

        status = await check_inference_health()

        found = status.sub_components[mlx_audio_server.SLUG]
        assert (found.status, found.message) == (expected, said)
        assert status.status == expected

    async def test_the_dashboard_card_and_modal_show_its_other_servers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No model, VRAM or models table of a server that is not there,
        and nothing to poll."""
        from types import SimpleNamespace

        from app.components.frontend.dashboard.cards.inference_card import (
            InferenceCard,
        )
        from app.components.frontend.dashboard.modals.inference_modal import (
            InferenceDetailDialog,
            OverviewSection,
        )
        from app.components.inference.overview import text_unset
        from tests._fake_ollama import speaking
        from tests.components.frontend._tree import tab_names, texts, walk

        speaking(monkeypatch)
        status = await check_inference_health()

        card = texts(InferenceCard(status).build())
        named = {speech_server.NAME, hearing_server.NAME, mlx_audio_server.NAME}
        assert {*named, "Healthy", "Not added"} <= set(card)
        assert NoEngine.LABEL in card
        assert not {"Active Model", "VRAM", "Models"} & set(card)

        polls: list[Any] = []
        page = SimpleNamespace(update=lambda: None, run_task=polls.append, data={})
        dialog = InferenceDetailDialog(status, page)  # type: ignore[arg-type]
        dialog.show()

        assert not {"Models", "Activity"} & set(tab_names(dialog))
        assert {text_unset(), *named, "Healthy", "Not added"} <= set(texts(dialog))
        assert not [n for n in walk(dialog) if isinstance(n, OverviewSection)]
        assert polls == []


@pytest.mark.parametrize(("action", "keep"), [("load", "45m"), ("unload", 0)])
async def test_a_load_keeps_the_model_as_long_as_a_chat_turn_does(
    monkeypatch: pytest.MonkeyPatch, action: str, keep: str | int
) -> None:
    """One setting (``OLLAMA_KEEP_ALIVE``) for the Overseer's load and every
    chat turn: a turn asking less would cut the load short."""
    monkeypatch.setattr(settings, "OLLAMA_KEEP_ALIVE", "45m")
    sent: list[dict[str, Any]] = []

    async def post(_self: Any, _path: str, body: dict[str, Any], _t: float) -> None:
        sent.append(body)

    monkeypatch.setattr(OllamaEngine, "_post", post)
    await OllamaEngine()._move(action, "qwen")

    assert sent[0]["keep_alive"] == keep


def _showing(
    models: dict[str, tuple[int, int]], created: list[dict[str, Any]]
) -> httpx.MockTransport:
    """An Ollama answering ``/api/show`` with each model's (``num_ctx``,
    trained) and taking ``/api/create``."""
    import json

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if request.url.path == "/api/create":
            created.append(body)
            return httpx.Response(200, json={"status": "success"})
        own, most = models[body["model"]]
        return httpx.Response(
            200,
            json={
                "parameters": f"temperature 1\nnum_ctx {own}" if own else "top_k 20",
                "model_info": {"qwen4_moe.context_length": most},
            },
        )

    return httpx.MockTransport(answer)


class TestFitContext:
    """Qwen 4 (1M) loaded at Ollama's 32k default and lost the start of a
    36k prompt (2026-12-04)."""

    async def test_each_model_gets_the_setting_up_to_what_it_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "OLLAMA_CONTEXT", 131072)
        created: list[dict[str, Any]] = []
        engine = OllamaEngine(
            "http://ollama:11434",
            transport=_showing(
                {"qwen4": (0, 1048576), "small": (0, 8192), "wide": (262144, 1048576)},
                created,
            ),
        )

        windows = await engine.fit_context(["qwen4", "small", "wide"])

        assert windows == {"qwen4": 131072, "small": 8192, "wide": 262144}
        # A larger window a model already has is kept, not cut to the setting.
        assert [(c["model"], c["parameters"]) for c in created] == [
            ("qwen4", {"num_ctx": 131072}),
            ("small", {"num_ctx": 8192}),
        ]

    async def test_unset_leaves_ollama_its_own(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "OLLAMA_CONTEXT", 0)
        created: list[dict[str, Any]] = []
        engine = OllamaEngine("http://ollama:11434", transport=_showing({}, created))

        assert await engine.fit_context(["qwen4"]) == {}
        assert created == []


class TestDescribe:
    """``/api/tags`` says nothing of an MLX model but its size, and of any
    model neither its window nor what it can do (2026-11-25, #2274)."""

    async def test_each_model_is_described_as_api_show_says(self) -> None:
        import json

        from app.components.inference.engine import InferenceModel

        def answer(request: httpx.Request) -> httpx.Response:
            if json.loads(request.content)["model"] == "gone":
                return httpx.Response(404, json={"error": "not found"})
            return httpx.Response(
                200,
                json={
                    "details": {
                        "format": "safetensors",
                        "family": "qwen4_moe",
                        "parameter_size": "56.8B",
                        "quantization_level": "nvfp4",
                    },
                    "model_info": {"qwen4_moe.context_length": 1048576},
                    "capabilities": ["completion", "tools", "vision", "thinking"],
                },
            )

        engine = OllamaEngine(
            "http://ollama:11434", transport=httpx.MockTransport(answer)
        )
        mlx = InferenceModel(name="qwen4:35b-a3b", model="qwen4:35b-a3b", size=1)
        gone = InferenceModel(name="gone", model="gone", size=1)

        described, kept = await engine.describe([mlx, gone])

        assert described.details.family == "qwen4_moe"
        assert described.details.parameter_size == "56.8B"
        assert described.details.quantization_level == "nvfp4"
        assert described.details.context_length == 1048576
        assert described.capabilities == ["completion", "tools", "vision", "thinking"]
        # One Ollama will not describe is synced as its list gave it.
        assert kept == gone
