"""Every engine the inference component tracks, in one read
(``inference.overview``): what each does, whether it answers, what it holds
and the memory it reports, who runs on it, and how to add one it lacks. The
Overseer page, the ``inference status`` command and its API all show it."""

from dataclasses import replace
from typing import Any
from urllib.parse import urlsplit

import pytest

from app.components.inference import overview, sampler
from app.components.inference.engine import InferenceServerStatus
from app.components.inference.llamacpp import LlamaCppEngine
from app.components.inference.ollama import OllamaEngine
from app.core import (
    embeddings_server,
    hearing_server,
    mlx_audio_server,
    speech_server,
)
from app.core.config import settings
from tests._fake_ollama import (
    EMBEDDINGS_READY,
    MLX_AUDIO_DOWN,
    MLX_AUDIO_READY,
    PARAKEET,
    RUNNING,
    SERVING,
    SPEECH_READY,
    FakeClient,
    embedding,
    hearing,
    no_chat,
    read_as,
    serve,
    speaking,
)


class Used:
    """The AI service's answer (``chat/engine_users``), as its shape."""

    def __init__(self, uses: list[tuple[str, str]]) -> None:
        self.uses = [type("Use", (), {"engine": e, "by": b})() for e, b in uses]


def _answers(monkeypatch: pytest.MonkeyPatch, used: Used | None) -> list[Any]:
    asked: list[Any] = []

    async def engine_users(session: Any, served: Any) -> Used | None:
        asked.append(served)
        return used

    monkeypatch.setattr(overview, "_engine_users", lambda: engine_users)
    return asked


@pytest.fixture(autouse=True)
def _serving(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeClient, "status", SERVING)
    serve(monkeypatch)
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", None)
    monkeypatch.setattr(settings, "HEARING_BASE_URL", None)
    _answers(monkeypatch, None)


def _row(found: overview.InferenceOverview, engine: str) -> overview.EngineRow:
    return next(r for r in found.engines if r.id == engine)


async def test_the_text_engine_says_what_it_holds_and_its_memory() -> None:
    found = await overview.read_overview(None)

    row = _row(found, OllamaEngine.NAME)
    assert (row.name, row.job, row.available) == ("Ollama", overview.TEXT, True)
    assert [(m.name, m.memory_bytes) for m in row.loaded] == [
        (RUNNING.name, RUNNING.size_vram)
    ]
    assert row.memory_bytes == RUNNING.size_vram
    assert found.reported_bytes == RUNNING.size_vram


async def test_an_engine_that_reports_no_memory_says_so_rather_than_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Quiet(FakeClient):
        NAME, LABEL = LlamaCppEngine.NAME, LlamaCppEngine.LABEL
        REPORTS_MEMORY = LlamaCppEngine.REPORTS_MEMORY

    serve(monkeypatch, Quiet)

    row = (await overview.read_overview(None)).engines[0]

    assert row.memory_bytes is None
    assert row.memory_note == overview.UNREPORTED
    assert "memory_bytes" not in row.model_dump(mode="json")

    monkeypatch.setattr(FakeClient, "status", InferenceServerStatus(available=False))
    down = (await overview.read_overview(None, serving=False)).engines[0]

    assert down.memory_note == overview.DOWN


async def test_with_nothing_reported_the_total_says_so_rather_than_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(FakeClient, "status", InferenceServerStatus(available=False))

    found = await overview.read_overview(None)

    assert overview.total_said(found) == overview.NOTHING_REPORTED


async def test_the_speech_server_is_a_row_with_the_memory_it_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    held = {"memory_bytes": 812 * 2**20, "loaded": True}
    speaking(monkeypatch, SPEECH_READY.model_copy(update=held))

    found = await overview.read_overview(None)

    row = _row(found, speech_server.SLUG)
    assert (row.name, row.job) == (speech_server.NAME, overview.SPEECH)
    assert row.memory_bytes == 812 * 2**20
    # ``tts-1`` is OpenAI's name for the model it holds, not a second one.
    assert [m.name for m in row.loaded] == ["kokoro"]
    assert found.reported_bytes == RUNNING.size_vram + 812 * 2**20


async def test_with_no_speech_server_set_none_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read() -> None:
        raise AssertionError("read with no SPEECH_BASE_URL")

    monkeypatch.setattr(sampler, "SPEECH", replace(sampler.SPEECH, read=read))

    found = await overview.read_overview(None)

    assert speech_server.SLUG not in [r.id for r in found.engines]


async def test_a_speech_server_keeping_its_memory_shut_names_the_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    speaking(
        monkeypatch, SPEECH_READY.model_copy(update={"closed": [speech_server.DEBUG]})
    )

    row = _row(await overview.read_overview(None), speech_server.SLUG)

    assert row.memory_bytes is None
    assert f"{speech_server.DEBUG}=true" in (row.memory_note or "")


async def test_the_hearing_server_is_a_row_with_what_it_holds_in_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hearing(monkeypatch)

    row = _row(await overview.read_overview(None), hearing_server.SLUG)

    assert (row.name, row.job) == (hearing_server.NAME, overview.HEARING)
    assert [m.name for m in row.loaded] == [PARAKEET]
    # speaches does not report its memory: said, never 0.
    assert row.memory_bytes is None
    assert row.memory_note == overview.UNREPORTED


async def test_with_no_hearing_server_set_none_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read() -> None:
        raise AssertionError("read with no HEARING_BASE_URL")

    monkeypatch.setattr(sampler, "HEARING", replace(sampler.HEARING, read=read))

    found = await overview.read_overview(None)

    assert hearing_server.SLUG not in [r.id for r in found.engines]
    to_add = {a.name: a for a in found.to_add}
    assert to_add[hearing_server.NAME].command == "aegis add inference[speaches]"
    assert "HEARING_BASE_URL" in to_add[hearing_server.NAME].how


async def test_the_embeddings_server_is_a_row_with_the_model_it_holds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    embedding(monkeypatch)
    _answers(monkeypatch, Used([(embeddings_server.SLUG, "Knowledge")]))

    row = _row(await overview.read_overview(object()), embeddings_server.SLUG)

    assert (row.name, row.job) == (embeddings_server.NAME, overview.EMBEDDINGS)
    assert row.available
    assert [m.name for m in row.loaded] == ["nomic-embed-text"]
    # llama.cpp does not report its memory: said, never 0.
    assert row.memory_note == overview.UNREPORTED
    assert row.used_by == ["Knowledge"]


@pytest.mark.parametrize(
    ("reading", "held", "note"),
    [
        (MLX_AUDIO_READY, MLX_AUDIO_READY.models, overview.UNREPORTED),
        (MLX_AUDIO_DOWN, [], overview.DOWN),
    ],
)
async def test_mlx_audio_is_a_speech_row_of_its_own_up_or_down(
    monkeypatch: pytest.MonkeyPatch, reading: Any, held: list[str], note: str
) -> None:
    """A call's voice spoke through mlx-audio, which was not running: the
    page listed Kokoro-FastAPI alone, reachable and used by no one, and
    said nothing of the server that was down (2026-12-16)."""
    speaking(monkeypatch)
    read_as(monkeypatch, mlx_audio_server, reading)
    _answers(monkeypatch, Used([(mlx_audio_server.SLUG, "Voice, speaking")]))

    found = await overview.read_overview(object())
    row = _row(found, mlx_audio_server.SLUG)

    assert (row.name, row.job) == (mlx_audio_server.NAME, overview.SPEECH)
    assert row.available is reading.available
    assert ([m.name for m in row.loaded], row.memory_note) == (held, note)
    assert row.used_by == ["Voice, speaking"]
    assert _row(found, speech_server.SLUG).used_by == []
    assert mlx_audio_server.NAME not in [a.name for a in found.to_add]


async def test_with_no_mlx_audio_set_none_is_asked_and_it_says_how(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read() -> None:
        raise AssertionError("read with no MLX_AUDIO_BASE_URL")

    monkeypatch.setattr(sampler, "MLX_AUDIO", replace(sampler.MLX_AUDIO, read=read))

    found = await overview.read_overview(None)

    assert mlx_audio_server.SLUG not in [r.id for r in found.engines]
    to_add = {a.name: a for a in found.to_add}
    assert to_add[mlx_audio_server.NAME].command == "make mlx-audio"
    assert "MLX_AUDIO_BASE_URL" in to_add[mlx_audio_server.NAME].how


def _containers(monkeypatch: pytest.MonkeyPatch, memory: dict[str, int]) -> None:
    """The container sampler's last reading: each service's memory."""
    rows: list[dict[str, Any]] = [
        {"service": s, "memory_value": m} for s, m in memory.items()
    ]
    # One kept from before rows named their service: passed over.
    rows.append({"memory_value": 2**20})

    async def sampled(page: str) -> dict[str, Any]:
        return {"rows": rows, "note": None}

    monkeypatch.setattr(overview.ui_runtime, "sampled", sampled)


async def test_an_engine_in_a_container_has_its_containers_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """llama.cpp reports none of its own; Docker knows what it uses."""
    embedding(monkeypatch)
    _containers(monkeypatch, {"embeddings": 300 * 2**20, "speaches": 2**30})

    found = await overview.read_overview(None)

    row = _row(found, embeddings_server.SLUG)
    assert row.memory_bytes == 300 * 2**20
    assert row.memory_note == overview.CONTAINER
    assert overview.memory_said(row) == "300.0 MB"
    # Into the bar's total, beside what Ollama reports of its own.
    assert found.reported_bytes == _row(found, "ollama").memory_bytes + 300 * 2**20


async def test_an_engine_that_reports_its_own_memory_keeps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    said = 812 * 2**20
    speaking(monkeypatch, SPEECH_READY.model_copy(update={"memory_bytes": said}))
    host = urlsplit(SPEECH_READY.base_url).hostname or ""
    _containers(monkeypatch, {host: 2**30})

    row = _row(await overview.read_overview(None), speech_server.SLUG)

    assert row.memory_bytes == said


async def test_from_a_host_shell_a_container_is_known_by_its_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """There the app reaches each at localhost, which names no service."""
    in_docker = property(lambda self: False)
    monkeypatch.setattr(type(overview.settings), "is_docker", in_docker)
    _containers(monkeypatch, {embeddings_server.SLUG: 300 * 2**20})
    row = overview.embeddings_row(
        EMBEDDINGS_READY.model_copy(update={"base_url": "http://localhost:8081"})
    )

    assert (await overview.contained(row)).memory_bytes == 300 * 2**20


async def test_with_no_embeddings_server_set_none_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read() -> None:
        raise AssertionError("read with no EMBEDDINGS_BASE_URL")

    monkeypatch.setattr(sampler, "EMBEDDINGS", replace(sampler.EMBEDDINGS, read=read))

    found = await overview.read_overview(None)

    assert embeddings_server.SLUG not in [r.id for r in found.engines]
    to_add = {a.name: a for a in found.to_add}
    assert to_add[embeddings_server.NAME].command == "aegis add inference[embeddings]"
    assert to_add[embeddings_server.NAME].job == overview.EMBEDDINGS


async def test_an_engine_it_lacks_says_how_to_add_it_never_a_button() -> None:
    found = await overview.read_overview(None)

    to_add = {a.name: a for a in found.to_add}
    assert to_add[speech_server.NAME].command == "aegis add inference[kokoro_fastapi]"
    assert "SPEECH_BASE_URL" in to_add[speech_server.NAME].how
    # One text engine per app: the other is a switch.
    assert to_add[LlamaCppEngine.LABEL].command == "aegis add inference[llamacpp]"
    assert "Switch" in to_add[LlamaCppEngine.LABEL].how
    assert OllamaEngine.LABEL not in to_add


async def test_each_engine_says_who_runs_on_it(monkeypatch: pytest.MonkeyPatch) -> None:
    speaking(monkeypatch)
    asked = _answers(
        monkeypatch,
        Used(
            [
                ("ollama", "Assistant"),
                (speech_server.SLUG, "Voice, speaking"),
                (hearing_server.SLUG, "Voice, listening"),
            ]
        ),
    )
    hearing(monkeypatch)

    found = await overview.read_overview(object())

    assert _row(found, "ollama").used_by == ["Assistant"]
    assert _row(found, speech_server.SLUG).used_by == ["Voice, speaking"]
    assert _row(found, hearing_server.SLUG).used_by == ["Voice, listening"]
    assert asked == [{"ollama": ["qwen2.5:7b", "llama3.1:8b"]}]


async def test_without_a_database_no_one_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = _answers(monkeypatch, Used([("ollama", "Assistant")]))

    found = await overview.read_overview(None)

    assert asked == [] and _row(found, "ollama").used_by == []


async def test_with_no_chat_server_there_is_no_text_row_and_each_is_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    no_chat(monkeypatch)

    found = await overview.read_overview(None)

    assert overview.TEXT not in [r.job for r in found.engines]
    to_add = {a.name: a for a in found.to_add}
    assert to_add[OllamaEngine.LABEL].command == "aegis add inference[ollama]"
    assert to_add[LlamaCppEngine.LABEL].command == "aegis add inference[llamacpp]"
    assert "Switch" not in to_add[OllamaEngine.LABEL].how


def test_the_samplers_it_is_read_from_are_the_ones_the_app_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One list: a server tailed for the page but not sampled would never
    change on it."""
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", "http://speech:8880/v1")

    assert [each.name for each in overview.samplers()] == [
        sampler.SAMPLER.name,
        sampler.SPEECH.name,
    ]
    assert overview.sampled() == {sampler.SAMPLER.name, sampler.SPEECH.name}
