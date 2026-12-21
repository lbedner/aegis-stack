"""Which engine the voice speaks and listens through (``voice/engine_use``):
the speech server, mlx-audio or the hearing server the inference component
tracks."""

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import hearing_server, mlx_audio_server, speech_server
from app.core.config import settings
from app.services.ai.domains.voice import engine_use


@pytest.mark.parametrize(
    ("speaks", "listens", "server", "job"),
    [
        ("local_server", "openai_whisper", speech_server, "speaking"),
        # Its own server, not the speech server's row: a voice on
        # Qwen3-TTS read as using no engine at all (2026-12-16).
        ("mlx_audio", "openai_whisper", mlx_audio_server, "speaking"),
        ("openai", "hearing_server", hearing_server, "listening"),
    ],
)
async def test_a_voice_on_a_server_of_yours_says_which(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    speaks: str,
    listens: str,
    server: Any,
    job: str,
) -> None:
    monkeypatch.setattr(settings, "TTS_PROVIDER", speaks)
    monkeypatch.setattr(settings, "STT_PROVIDER", listens)

    uses = await engine_use.voice_uses(async_db_session)

    assert [(u.engine, u.by) for u in uses] == [(server.SLUG, f"Voice, {job}")]
