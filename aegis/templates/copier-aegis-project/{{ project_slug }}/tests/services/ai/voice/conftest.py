"""Shared fixtures for voice service tests."""

from importlib.util import find_spec
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.ai.domains.voice import (
    AudioFormat,
    ModelInfo,
    OpenAIVoice,
    ProviderInfo,
    SpeechResult,
    STTProvider,
    TTSProvider,
    VoiceInfo,
    VoiceSettingsResponse,
)
from tests._voice_settings import voice_settings

# A cascade call's ear runs on numpy, which only a stack with a local
# model installs (onnxruntime brings it).
collect_ignore_glob = [] if find_spec("numpy") else ["test_cascade_*.py"]


@pytest.fixture
def mock_voice_settings() -> MagicMock:
    """Create mock settings for voice service testing."""
    return voice_settings(
        TTS_MODEL="tts-1", TTS_VOICE=OpenAIVoice.ALLOY.value, STT_MODEL="whisper-1"
    )


@pytest.fixture
def sample_tts_provider() -> ProviderInfo:
    """Create a sample TTS provider."""
    return ProviderInfo(
        id=TTSProvider.OPENAI.value,
        name="OpenAI",
        type="tts",
        requires_api_key=True,
        api_key_env_var="OPENAI_API_KEY",
        is_local=False,
        description="OpenAI Text-to-Speech API",
    )


@pytest.fixture
def sample_stt_provider() -> ProviderInfo:
    """Create a sample STT provider."""
    return ProviderInfo(
        id=STTProvider.OPENAI_WHISPER.value,
        name="OpenAI Whisper",
        type="stt",
        requires_api_key=True,
        api_key_env_var="OPENAI_API_KEY",
        is_local=False,
        description="OpenAI Whisper API",
    )


@pytest.fixture
def sample_tts_model() -> ModelInfo:
    """Create a sample TTS model."""
    return ModelInfo(
        id="tts-1",
        name="TTS-1",
        provider_id=TTSProvider.OPENAI.value,
        quality="standard",
        description="Standard quality TTS model",
        supports_streaming=True,
    )


@pytest.fixture
def sample_stt_model() -> ModelInfo:
    """Create a sample STT model."""
    return ModelInfo(
        id="whisper-1",
        name="Whisper-1",
        provider_id=STTProvider.OPENAI_WHISPER.value,
        quality="standard",
        description="OpenAI Whisper transcription model",
        supports_streaming=False,
    )


@pytest.fixture
def sample_voice() -> VoiceInfo:
    """Create a sample voice."""
    return VoiceInfo(
        id=OpenAIVoice.ALLOY.value,
        name="Alloy",
        provider_id=TTSProvider.OPENAI.value,
        model_ids=["tts-1", "tts-1-hd"],
        description="Neutral, balanced voice",
        tone="Even",
        gender="neutral",
        preview_text="Hello, I'm {voice_name}. How can I help?",
    )


@pytest.fixture
def sample_voice_settings() -> VoiceSettingsResponse:
    """Create sample voice settings."""
    return VoiceSettingsResponse(
        tts_provider=TTSProvider.OPENAI.value,
        tts_model="tts-1",
        tts_voice=OpenAIVoice.ALLOY.value,
        tts_speed=1.0,
        stt_provider=STTProvider.OPENAI_WHISPER.value,
        stt_model="whisper-1",
        stt_language=None,
    )


@pytest.fixture
def mock_speech_result() -> SpeechResult:
    """Create a mock speech result."""
    return SpeechResult(
        audio=b"mock_audio_data",
        format=AudioFormat.MP3,
        duration_seconds=2.5,
        provider=TTSProvider.OPENAI,
    )


@pytest.fixture
def mock_tts_service() -> AsyncMock:
    """Create a mock TTS service."""
    service = AsyncMock()
    service.synthesize = AsyncMock(
        return_value=SpeechResult(
            audio=b"mock_audio_data",
            format=AudioFormat.MP3,
            duration_seconds=2.5,
            provider=TTSProvider.OPENAI,
        )
    )
    return service


@pytest.fixture
def mock_ai_service(mock_tts_service: AsyncMock) -> MagicMock:
    """Create a mock AI service with TTS component."""
    service = MagicMock()
    service.tts = mock_tts_service
    return service


@pytest.fixture
def renders(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each source a clone's clip was rendered from, in order: a render
    says ``RIFF-<source>`` (no speech server is asked), and no clip is held
    over from an earlier test."""
    from app.services.ai.domains.voice.tts import cloning

    rendered: list[str] = []

    async def render(source: str) -> bytes:
        rendered.append(source)
        return f"RIFF-{source}".encode()

    monkeypatch.setattr(cloning, "render", render)
    monkeypatch.setattr(cloning, "CLIPS", {})
    return rendered
