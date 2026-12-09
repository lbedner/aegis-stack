"""
TTS (Text-to-Speech) service configuration.

Configuration management for TTS providers and settings.
Follows the same pattern as STTConfig for consistency.
"""

from typing import Any, Self

from pydantic import BaseModel, Field

from app.core import secrets
from app.core.voice_settings import TTS_SPEED_MAX, TTS_SPEED_MIN, setting_default

from ..models import (
    DEFAULT_TTS_MODELS,
    DEFAULT_TTS_PROVIDER,
    DEFAULT_TTS_VOICES,
    TTS_KEYS,
    TTSProvider,
    server_url,
    unserved,
)


class TTSConfig(BaseModel):
    """
    TTS service configuration that integrates with main app settings.

    Provides typed access to TTS configuration with validation
    and sensible defaults.
    """

    provider: TTSProvider = DEFAULT_TTS_PROVIDER
    model: str | None = None  # None = use provider default
    voice: str | None = None  # None = use provider default
    speed: float = Field(
        default=setting_default("TTS_SPEED"), ge=TTS_SPEED_MIN, le=TTS_SPEED_MAX
    )
    instructions: str | None = None  # how to say it; gpt-4o models only
    # A speech server's address and which server it is (``local_server``).
    server_url: str | None = None
    server: str = setting_default("SPEECH_SERVER")

    @classmethod
    def from_settings(cls, settings: Any) -> Self:
        """Create configuration from main application settings."""
        provider_str = getattr(settings, "TTS_PROVIDER", DEFAULT_TTS_PROVIDER.value)

        try:
            provider = TTSProvider(provider_str)
        except ValueError:
            provider = DEFAULT_TTS_PROVIDER

        from ..catalog import steers  # it imports this module
        from ..delivery import spoken_by

        config = cls(
            provider=provider,
            model=getattr(settings, "TTS_MODEL", None),
            voice=getattr(settings, "TTS_VOICE", None),
            speed=getattr(settings, "TTS_SPEED", None) or setting_default("TTS_SPEED"),
            server_url=server_url(provider, settings),
            server=getattr(settings, "SPEECH_SERVER", setting_default("SPEECH_SERVER")),
        )
        # The voice's delivery, put together for the model that says it.
        config.instructions = spoken_by(settings, steers(config.get_model()))
        return config

    def get_model(self) -> str:
        """The model to use (else the provider's default), where it speaks
        the voice; else one that does (``speaking_model``): a provider's
        models need not speak the same voices (Qwen's Base only clones,
        OpenAI's tts-1 none of its newest)."""
        from ..catalog import get_voice, speaking_model  # it imports this module

        model = self.model or DEFAULT_TTS_MODELS[self.provider]
        voice = get_voice(self.get_voice())
        if voice is None or voice.provider_id != self.provider.value:
            return model  # a voice of another provider's: none of these speak it
        return speaking_model(voice.id, model) or model

    def get_voice(self) -> str:
        """Get the voice to use, falling back to provider default."""
        return self.voice or DEFAULT_TTS_VOICES[self.provider]

    async def get_api_key(self, settings: Any) -> str | None:
        """Get API key for the current provider, read now (``.env``, then the
        secrets store)."""
        key_name = TTS_KEYS.get(self.provider)
        if key_name:
            return await secrets.get(key_name, source=settings)

        return None  # Local providers don't need API keys

    async def validation_errors(self, settings: Any) -> list[str]:
        """
        Validate TTS configuration and return list of issues.

        Returns:
            List of validation error messages (empty if valid)
        """
        errors = []

        # Check API key for cloud providers
        if key_name := TTS_KEYS.get(self.provider):
            api_key = await self.get_api_key(settings)
            if not api_key:
                errors.append(
                    f"Missing API key for {self.provider.value}. "
                    f"Set {key_name} environment variable."
                )
        if refused := unserved(self.provider, self.server_url):
            errors.append(refused)

        return errors

    async def is_available(self, settings: Any) -> bool:
        """Check if the configured provider is available."""
        return not await self.validation_errors(settings)


def get_tts_config(settings: Any) -> TTSConfig:
    """Get TTS configuration from application settings."""
    return TTSConfig.from_settings(settings)
