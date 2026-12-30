"""An Ollama server for tests (``app.components.inference``): one model
loaded and two installed, behind a client that answers without a network;
and the servers it tracks beside it (speech, mlx-audio, hearing,
embeddings), up and down. Shared by the inference
component's tests and the Overseer Inference page's, so it ships with the
component, not with either frontend."""

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.components.inference import library
from app.components.inference.engine import (
    BaseInferenceEngine,
    InferenceModel,
    InferenceServerStatus,
    ModelDetails,
    RunningModel,
)
from app.components.inference.library import (
    Fetching,
    Held,
    LibraryError,
    ModelLibrary,
    Offer,
    Shelf,
)
from app.components.inference.ollama import OllamaEngine
from app.components.inference.splash_library import SplashLibrary
from app.core import discovery
from app.core.embeddings_server import EmbeddingsServerReading
from app.core.hearing_server import HearingServerReading
from app.core.speech_server import SpeechServerReading
from tests._speech_server import PARAKEET

NOW = datetime(2026, 9, 30, 12, 0, tzinfo=UTC)
DETAILS = ModelDetails(
    parameter_size="7.6B", quantization_level="Q4_K_M", context_length=32768
)


def _installed(name: str) -> InferenceModel:
    return InferenceModel(
        name=name,
        model=name,
        size=4 * 1024**3,
        digest="0123456789abcdef" * 4,
        modified_at=NOW - timedelta(days=2),
        details=DETAILS,
        capabilities=["completion", "tools"],
    )


RUNNING = RunningModel(
    name="qwen2.5:7b",
    model="qwen2.5:7b",
    size=4 * 1024**3,
    size_vram=int(4.2 * 1024**3),
    digest="0123456789abcdef" * 4,
    details=DETAILS,
    expires_at=NOW + timedelta(minutes=30),
)
SERVING = InferenceServerStatus(
    available=True,
    version="0.12.3",
    running_models=[RUNNING],
    installed_models=[_installed("qwen2.5:7b"), _installed("llama3.1:8b")],
    total_vram_gb=4.2,
)

SPEECH_URL = "http://host.docker.internal:8880/v1"
SPEECH_READY = SpeechServerReading(
    base_url=SPEECH_URL,
    available=True,
    models=["kokoro", "tts-1"],
    voices=["af_heart", "bm_george"],
)
SPEECH_DOWN = SpeechServerReading(base_url=SPEECH_URL, available=False, error="refused")
HEARING_URL = "http://speaches:8000/v1"
HEARING_READY = HearingServerReading(
    base_url=HEARING_URL, available=True, models=[PARAKEET], loaded=[PARAKEET]
)
EMBEDDINGS_READY = EmbeddingsServerReading(
    base_url="http://embeddings:8080", available=True, models=["nomic-embed-text"]
)


def read_as(monkeypatch: pytest.MonkeyPatch, server: Any, reading: Any) -> None:
    """A server of yours (its ``app.core`` module) set at ``reading``'s
    address and faked: it reads as ``reading``."""
    from app.core.config import settings

    async def read(url: str) -> Any:
        return reading

    monkeypatch.setattr(settings, server.SETTING, reading.base_url)
    monkeypatch.setattr(server, "read", read)


def speaking(
    monkeypatch: pytest.MonkeyPatch, reading: SpeechServerReading = SPEECH_READY
) -> list[tuple[str, ...]]:
    """The speech server set and faked (``app.core.speech_server``): it
    reads as ``reading``, says every line as ``b"ID3"`` and takes every
    action it knows. Returns each line said and action taken."""
    from app.core import speech_server

    done: list[tuple[str, ...]] = []

    async def say(url: str, text: str, voice: str) -> bytes:
        done.append(("say", text, voice))
        return b"ID3"

    async def move(url: str, action: str) -> None:
        if action not in speech_server.ACTIONS:
            raise ValueError(f"No action {action}.")
        done.append(("move", action))

    read_as(monkeypatch, speech_server, reading)
    for name, fake in (("say", say), ("move", move)):
        monkeypatch.setattr(speech_server, name, fake)
    return done


MLX_AUDIO_URL = "http://host.docker.internal:8881/v1"
# mlx-audio lists the models it has loaded, and no voices.
MLX_AUDIO_READY = SpeechServerReading(
    base_url=MLX_AUDIO_URL, available=True, models=["Qwen3-TTS-0.6B"]
)
MLX_AUDIO_DOWN = SpeechServerReading(
    base_url=MLX_AUDIO_URL, available=False, error="refused"
)


def hearing(
    monkeypatch: pytest.MonkeyPatch, reading: HearingServerReading = HEARING_READY
) -> list[tuple[str, ...]]:
    """The hearing server set and faked (``app.core.hearing_server``): it
    reads as ``reading`` and takes every action it knows. Returns each
    action taken."""
    from app.core import hearing_server

    done: list[tuple[str, ...]] = []

    async def move(url: str, action: str, model: str) -> None:
        if action not in hearing_server.ACTIONS:
            raise ValueError(f"No action {action}.")
        done.append(("move", action, model))

    read_as(monkeypatch, hearing_server, reading)
    monkeypatch.setattr(hearing_server, "move", move)
    return done


def embedding(
    monkeypatch: pytest.MonkeyPatch,
    reading: EmbeddingsServerReading = EMBEDDINGS_READY,
) -> None:
    """The embeddings server set and faked (``app.core.embeddings_server``):
    it reads as ``reading``."""
    from app.core import embeddings_server

    read_as(monkeypatch, embeddings_server, reading)


class FakeClient(OllamaEngine):
    """The real client's dispatch (``move``) over faked server calls."""

    status = SERVING
    loaded: bool = True
    calls: list[tuple[str, ...]] = []

    def __init__(self, base_url: str | None = None) -> None:
        self.base_url = base_url or "http://host.docker.internal:11434"

    async def get_server_status(self) -> InferenceServerStatus:
        return self.status

    async def _move(self, action: str, model_name: str) -> None:
        FakeClient.calls.append((action, model_name))
        if not self.loaded:
            raise httpx.HTTPError("the server refused")


def serve(
    monkeypatch: pytest.MonkeyPatch, client: type[FakeClient] = FakeClient
) -> list[tuple[str, ...]]:
    """Answer every caller of ``get_inference_engine`` with ``client``, the
    app's engine being the one it is (a llama.cpp stack's too), and start
    the activity tracker afresh. Returns each action taken."""
    from app.components import inference
    from app.components.inference import activity
    from app.core.config import settings

    monkeypatch.setattr(settings, "INFERENCE_ENGINE", client.NAME)
    if hasattr(settings, "AI_PROVIDER"):  # none without the AI service
        monkeypatch.setattr(settings, "AI_PROVIDER", client.NAME)
    monkeypatch.setitem(inference.ENGINES, client.NAME, client)
    monkeypatch.setattr(activity, "_tracker", activity.ActivityTracker())
    # Its host section too, which a stack with no chat server leaves out.
    from app.components.inference import sampler
    from app.services.system import samplers

    monkeypatch.setitem(samplers.HOSTS, "inference", sampler.HOST)
    done: list[tuple[str, ...]] = []
    monkeypatch.setattr(FakeClient, "calls", done)
    return done


def engine(
    name: str, answer: Callable[[httpx.Request], httpx.Response]
) -> BaseInferenceEngine:
    """The engine ``name`` in ``ENGINES``, its server answered by ``answer``."""
    from app.components.inference import ENGINES

    return ENGINES[name]("http://engine:1", transport=httpx.MockTransport(answer))


def metered(monkeypatch: pytest.MonkeyPatch, name: str, routes: dict[str, Any]) -> None:
    """The app's engine (``serve``) giving engine ``name``'s ``/metrics``
    as ``routes`` answers it; its status still ``FakeClient``'s."""
    from app.components.inference import ENGINES

    like = ENGINES[name]

    class Metered(FakeClient):
        LABEL = like.LABEL
        METRICS = like.METRICS

        def __init__(self, base_url: str | None = None) -> None:
            super().__init__(base_url)
            self._transport = httpx.MockTransport(serving(routes))

    serve(monkeypatch, Metered)


def no_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app with no chat model server (``inference[no_chat]``)."""
    from app.components.inference.engine import NoEngine
    from app.core.config import settings

    monkeypatch.setattr(settings, "INFERENCE_ENGINE", NoEngine.NAME)


# The same server over HTTP, by path: what the engine contract test reads
# through the real ``OllamaEngine``.
ROUTES = {
    "/api/version": {"version": SERVING.version},
    "/api/tags": {
        "models": [m.model_dump(mode="json") for m in SERVING.installed_models]
    },
    "/api/ps": {"models": [RUNNING.model_dump(mode="json")]},
}


# A stand-in server: a ``MockTransport`` handler.
Answer = Callable[[httpx.Request], httpx.Response]


def serving(routes: dict[str, Any]) -> Answer:
    """A ``MockTransport`` handler answering each path from ``routes``, a
    path with its query first where ``routes`` has it."""

    def answer(request: httpx.Request) -> httpx.Response:
        path, query = request.url.path, request.url.query.decode()
        key = f"{path}?{query}" if f"{path}?{query}" in routes else path
        if isinstance(found := routes[key], str):  # ``/metrics`` is text
            return httpx.Response(200, text=found)
        return httpx.Response(200, json=found)

    return answer


def recording(answer: Answer) -> tuple[Answer, list[httpx.Request]]:
    """``answer``, and what it is asked."""
    asked: list[httpx.Request] = []

    def recorded(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answer(request)

    return recorded, asked


def down(request: httpx.Request) -> httpx.Response:
    """A ``MockTransport`` handler for a server that is not there."""
    raise httpx.ConnectError("refused", request=request)


def pulled(
    ollama: Path, repo: str, tag: str, data: bytes, kind: str = "", v2: bool = False
) -> Path:
    """A model Ollama pulled onto disk (``ollama_library``): its blob, and a
    manifest naming it; a GGUF model's layer unless ``kind`` says otherwise.
    ``v2``: Ollama 0.40's store, the manifest a blob linked from
    ``manifests-v2``."""
    from app.components.inference.ollama_library import GGUF_LAYER

    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    blob = ollama / "blobs" / digest.replace(":", "-")
    blob.parent.mkdir(parents=True, exist_ok=True)
    blob.write_bytes(data)
    manifest = ollama / ("manifests-v2" if v2 else "manifests") / repo / tag
    manifest.parent.mkdir(parents=True, exist_ok=True)
    layer = {"mediaType": kind or GGUF_LAYER, "digest": digest}
    text = json.dumps({"layers": [layer]})
    if v2:
        kept = blob.with_name(f"sha256-{hashlib.sha256(text.encode()).hexdigest()}")
        kept.write_text(text)
        manifest.symlink_to(kept)
    else:
        manifest.write_text(text)
    return blob


def shelved(
    monkeypatch: pytest.MonkeyPatch, shelf: Shelf | None
) -> list[tuple[str, str]]:
    """The app's engine one with a model library, whose host side says
    ``shelf`` (None: it is not running); what was asked of it."""

    class Shelved(FakeClient):
        RESTARTS = True

        @classmethod
        def library(cls) -> ModelLibrary:
            return SplashLibrary()

    serve(monkeypatch, Shelved)
    asked: list[tuple[str, str]] = []

    async def labs(models: Iterable[str]) -> dict[str, str]:
        return {m: "maker" for m in models if m.startswith("owner/H")}

    async def read(engine: type[BaseInferenceEngine]) -> Shelf | None:
        return shelf

    async def ask(engine: type[BaseInferenceEngine], action: str, model: str) -> None:
        if shelf is not None and model == shelf.serving:
            raise LibraryError(f"serving {model}")
        asked.append((action, model))

    async def search(engine: type[BaseInferenceEngine], query: str) -> list[Offer]:
        if query == "down":
            raise LibraryError("Hugging Face did not answer")
        found = Offer(model="owner/Found-4bit", name="Found-4bit", size=5 * 10**9)
        dates = {"released": datetime(2026, 12, 19), "updated": datetime(2026, 12, 20)}
        return [found.model_copy(update=dates)]

    monkeypatch.setattr(library, "read", read)
    monkeypatch.setattr(library, "labs", labs)
    page = discovery.optional("app.components.web_frontend.overseer_inference_library")
    if page is not None:
        monkeypatch.setattr(page, "_logos", {})
    monkeypatch.setattr(library, "ask", ask)
    monkeypatch.setattr(library, "search", search)
    return asked


GB = 10**9
SHELF = Shelf(
    held=[
        Held(model="qwen2.5:7b", size=20 * GB),
        Held(model="owner/Here-4bit", size=10 * GB),
    ],
    suggested=[
        Offer(model="owner/Fits-4bit", name="Fits", size=9 * GB, about="Fast"),
        Offer(model="owner/Big-4bit", name="Big", size=9 * GB, memory=96 * GB),
        Offer(model="owner/Huge-4bit", name="Huge", size=900 * GB),
        Offer(model="owner/Here-4bit", name="Here", size=10 * GB),
    ],
    serving="qwen2.5:7b",
    memory=48 * GB,
    free=100 * GB,
)
ARRIVING = SHELF.model_copy(
    update={"fetching": Fetching(model="owner/Next-4bit", arrived=GB, of=9 * GB)}
)
