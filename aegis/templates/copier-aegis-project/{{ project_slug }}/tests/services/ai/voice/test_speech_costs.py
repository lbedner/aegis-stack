"""Hearing and speaking cost money too.

Every transcription and every spoken reply was recorded at $0 (a TODO in
both services). Each is now priced at the catalog's rates and written to
the one usage ledger (``llm_usage``, action ``stt``/``tts``) beside the
model calls and live calls.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

import app.core.db as db_module
from app.services.ai.domains.spend import recording as usage_recording
from app.services.ai.domains.voice.models import SpeechTokens
from app.services.ai.domains.voice.stt import STTService
from app.services.ai.domains.voice.tts import TTSService
from app.services.ai.models.llm import LLMUsage
from tests._session import opens, rows_of
from tests._voice_catalog import seed_voice_catalog
from tests._voice_settings import voice_settings


@pytest.fixture
async def ledger(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncSession:
    monkeypatch.setattr(db_module, "get_async_session", opens(async_db_session))
    monkeypatch.setattr(usage_recording, "get_async_session", opens(async_db_session))
    await seed_voice_catalog(async_db_session)
    return async_db_session


# A line said by a realtime model, which bills by its tokens.
SAID = SpeechTokens(input_tokens=40, output_tokens=120, output_audio_tokens=100)


@pytest.mark.parametrize(
    ("model", "measure", "cost"),
    [
        ("gpt-transcribe", {"input_seconds": 60}, 0.0045),
        ("gpt-4o-mini-transcribe", {"input_seconds": 60}, 0.003),
        ("tts-1", {"characters": 1_000_000}, 15.0),
        # Billed by the second of speech, not the character.
        ("gpt-4o-mini-tts", {"characters": 900, "output_seconds": 60}, 0.015),
        # Never by the character: 40 text tokens in at $0.60/M, 20 out at
        # $2.40/M and 100 of audio out at $20/M.
        ("gpt-realtime-2.1-mini", {"characters": 900, "tokens": SAID}, 0.002072),
        ("never-heard-of-it", {"input_seconds": 60}, 0.0),
        ("gpt-transcribe", {}, 0.0),
    ],
)
async def test_a_measure_is_priced_at_its_models_rate(
    ledger: AsyncSession, model: str, measure: dict[str, Any], cost: float
) -> None:
    """Every rate is the catalog's: a model bills by the measures it lists."""
    assert await usage_recording.speech_cost(model, **measure) == pytest.approx(cost)


HEARD = {"input_duration_seconds": 30}
SPOKEN = {"input_characters": 2_000, "output_duration_seconds": None}


@pytest.mark.parametrize(
    ("service", "voice", "used", "row", "cost"),
    [
        (
            STTService,
            {"STT_MODEL": "gpt-transcribe"},
            HEARD,
            ("stt", "gpt-transcribe", 30, 0, 0),
            0.00225,
        ),
        (
            TTSService,
            {"TTS_MODEL": "tts-1"},
            SPOKEN,
            ("tts", "tts-1", None, 0, 0),
            0.03,
        ),
        (
            TTSService,
            {"TTS_MODEL": "gpt-realtime-2.1-mini", "TTS_VOICE": "marin"},
            {"input_characters": 12, "output_duration_seconds": 1.5, "tokens": SAID},
            ("tts", "gpt-realtime-2.1-mini", 1.5, 40, 120),
            0.002072,
        ),
    ],
    ids=["heard", "spoken", "spoken by a realtime model"],
)
async def test_what_is_heard_or_spoken_is_priced_and_in_the_ledger(
    ledger: AsyncSession,
    service: type[STTService] | type[TTSService],
    voice: dict[str, str],
    used: dict[str, Any],
    row: tuple[str, str, float | None, int, int],
    cost: float,
) -> None:
    await service(voice_settings(**voice))._record_usage(
        **used, latency_ms=900, user_id="0", success=True, error_message=None
    )

    (kept,) = await rows_of(ledger, LLMUsage)
    assert row == (
        kept.action,
        kept.model_id,
        kept.audio_seconds,
        kept.input_tokens,
        kept.output_tokens,
    )
    assert (kept.total_cost, kept.duration_ms) == (pytest.approx(cost), 900)
