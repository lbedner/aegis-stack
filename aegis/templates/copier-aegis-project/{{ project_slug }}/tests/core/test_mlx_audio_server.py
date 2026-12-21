"""mlx-audio, the second speech server (``app/core/mlx_audio_server.py``):
what it answers about itself. The server is a stub; the real client's
requests are answered in the test."""

import pytest

from app.core import mlx_audio_server
from tests._speech_server import serving

URL = "http://localhost:8881/v1"
LOADED = {"/v1/models": {"object": "list", "data": [{"id": "Qwen3-TTS-0.6B"}]}}


async def test_a_server_that_is_up_reads_as_up_with_what_it_has_loaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read as Kokoro-FastAPI is, it was never up: mlx-audio refuses a
    voice listing that names no model (400), and has none of Kokoro's
    report routes, so only its models are asked for (2026-12-16)."""
    sent = serving(monkeypatch, LOADED | {"/v1/audio/voices": 400})

    reading = await mlx_audio_server.read(URL)

    assert (reading.available, reading.models) == (True, ["Qwen3-TTS-0.6B"])
    assert [r.url.path for r in sent] == ["/v1/models"]
