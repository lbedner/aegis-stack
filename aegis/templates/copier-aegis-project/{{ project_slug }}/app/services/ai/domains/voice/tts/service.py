"""
Text-to-Speech service.

Provides a high-level interface for speech synthesis with provider abstraction,
configuration management, and streaming support.
"""

from collections import OrderedDict
from collections.abc import AsyncIterator
import logging
import time
from typing import Any, NamedTuple

from app.core.speech_server import SpeechServerError

from ..models import (
    MEDIA_TYPES,
    CannotRunError,
    SpeechRequest,
    SpeechResult,
    SpeechTokens,
    TTSProvider,
    server_url,
    speech_format,
)
from ..spoken import pronounced
from . import length
from .config import TTSConfig, get_tts_config
from .providers import BaseTTSProvider, get_tts_provider

logger = logging.getLogger(__name__)

# Previews said this process (``synthesize(keep=True)``), by what decides
# their sound (``TTSService._sound``): a second play is instant, a cold
# local model is waited on once. A changed choice is a new key; a voice whose
# sound changes under its id (a clip reworded) is ``forget``-ed.
# ponytail: per process, the oldest of 128 dropped (~10 MB); Redis if
# previews should outlive a restart or be shared between workers.
# ponytail: a Gemini preview its lite fallback answered (quota, a timeout)
# is kept as the main model's until the process restarts.


class Sound(NamedTuple):
    """What decides how a line sounds (``TTSService._sound``)."""

    provider: str
    server_url: str
    model: str
    voice: str
    line: str  # the request as sent, its delivery and speed in it


KEPT: OrderedDict[Sound, SpeechResult] = OrderedDict()
KEPT_MAX = 128


def forget(voice: str) -> None:
    """Every preview kept of ``voice``: said again when next played."""
    for key in [k for k in KEPT if k.voice == voice]:
        del KEPT[key]


# What a provider's answer means, by the HTTP status it answered with: said
# on the page in place of its own text, which can carry a key or a URL.
UNSAID = {
    **dict.fromkeys((401, 403), "The voice's provider refused its key."),
    404: "The voice's provider does not have this model.",
    429: "The voice's provider is out of quota for now. Try later, or another voice.",
    **dict.fromkeys(
        (500, 502, 503, 504), "The voice's provider is busy. Try again in a moment."
    ),
}


def unsaid(exc: BaseException) -> str:
    """Why speech could not be made, safe to show: the app's own refusal
    (a server of yours that is not running too),
    or what the provider's answer means (``UNSAID``), found down the chain
    of causes; never the provider's text, which the log has."""
    seen: set[int] = set()
    cause: BaseException | None = exc
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, CannotRunError | SpeechServerError):
            return str(cause)
        if said := UNSAID.get(getattr(cause, "status_code", None) or 0):
            return said
        if isinstance(cause, TimeoutError):
            return "The voice's provider did not answer in time."
        if isinstance(cause, ConnectionError):  # a speech server not running
            return "The voice's provider could not be reached."
        cause = cause.__cause__
    return "The voice could not be made. The log says why."


class TTSService:
    """Text-to-Speech service with provider abstraction.

    Manages TTS provider lifecycle and provides a unified synthesis interface.
    Supports lazy-loading of providers and configuration from application settings.

    Example usage:
        ```python
        from app.services.ai.domains.voice.tts import TTSService, SpeechRequest

        # Initialize with settings
        tts = TTSService(settings)

        # Or with explicit configuration
        from app.services.ai.domains.voice.models import TTSProvider
        tts = TTSService(provider=TTSProvider.OPENAI, voice="nova")

        # Synthesize speech
        request = SpeechRequest(text="Hello, world!")
        result = await tts.synthesize(request)

        # Save audio
        with open("hello.mp3", "wb") as f:
            f.write(result.audio)
        ```
    """

    def __init__(
        self,
        settings: Any | None = None,
        provider: TTSProvider | None = None,
        model: str | None = None,
        voice: str | None = None,
        api_key: str | None = None,
    ) -> None:
        """Initialize TTS service.

        Args:
            settings: Application settings object (optional).
                If provided, reads TTS configuration from settings.
            provider: Explicit TTS provider to use (overrides settings).
            model: Explicit model name to use (overrides settings).
            voice: Explicit voice to use (overrides settings).
            api_key: Explicit API key for cloud providers (overrides settings).
        """
        self._settings = settings
        self._explicit_api_key = api_key
        self._provider_instance: BaseTTSProvider | None = None
        self._provider_key: str | None = None

        # Build config from settings or explicit values
        if provider or model or voice:
            # Explicit configuration overrides settings
            chosen = provider or TTSProvider.OPENAI
            self._config = TTSConfig(
                provider=chosen,
                model=model,
                voice=voice,
                server_url=server_url(chosen, settings) if settings else None,
            )
        elif settings:
            # Load from settings
            self._config = get_tts_config(settings)
        else:
            # Default configuration
            self._config = TTSConfig()

    @property
    def config(self) -> TTSConfig:
        """Get the current TTS configuration."""
        return self._config

    @property
    def provider_type(self) -> TTSProvider:
        """Get the configured TTS provider type."""
        return self._config.provider

    @property
    def model(self) -> str:
        """Get the configured model name (with provider default fallback)."""
        return self._config.get_model()

    @property
    def media_type(self) -> str:
        """What its audio is served as, known before any is made (a stream's
        response starts before its first byte)."""
        return MEDIA_TYPES[speech_format(self.provider_type, self.model)]

    @property
    def voice(self) -> str:
        """Get the configured voice (with provider default fallback)."""
        return self._config.get_voice()

    async def _get_api_key(self) -> str | None:
        """Get API key for the current provider."""
        if self._explicit_api_key:
            return self._explicit_api_key

        if self._settings:
            return await self._config.get_api_key(self._settings)

        return None

    async def _get_provider(self) -> BaseTTSProvider:
        """Get or create the TTS provider instance; rebuilt when the
        key changes, so one saved while the app runs takes effect."""
        api_key = await self._get_api_key()
        if self._provider_instance is None or api_key != self._provider_key:
            self._provider_key = api_key
            provider_type = self.provider_type
            model = self.model
            voice = self.voice

            logger.info(f"Initializing TTS provider: {provider_type.value}")

            self._provider_instance = get_tts_provider(
                provider=provider_type,
                api_key=api_key,
                model=model,
                voice=voice,
                server_url=self._config.server_url,
                server=self._config.server,
            )

        return self._provider_instance

    def _configured(self, request: SpeechRequest) -> SpeechRequest:
        """The request with what it leaves unset taken from the settings.
        The settings' speed and delivery instructions are sent unless the
        request names its own; the text is said the pronunciation list's way
        (``spoken.pronounced``), whoever asked for it."""
        return request.model_copy(
            update={
                "text": pronounced(request.text),
                "speed": request.speed or self._config.speed,
                "instructions": request.instructions or self._config.instructions,
            }
        )

    def _sound(self, request: SpeechRequest) -> Sound:
        """What decides how ``request`` sounds: the engine (its server), the
        model, the voice, and the line as sent (delivery and speed
        included)."""
        sent = self._configured(request)
        return Sound(
            self.provider_type.value,
            str(self._config.server_url),
            self.model,
            sent.voice or self.voice,
            sent.model_dump_json(exclude={"voice"}),
        )

    async def synthesize(
        self,
        request: SpeechRequest,
        user_id: str | None = None,
        *,
        keep: bool = False,
    ) -> SpeechResult:
        """Synthesize speech from text.

        Args:
            request: SpeechRequest containing text and synthesis options.
            user_id: Optional user identifier for usage tracking.
            keep: A preview: said once a process for what decides its
                sound, and played from ``KEPT`` after.

        Returns:
            SpeechResult with synthesized audio data and metadata.

        Raises:
            RuntimeError: If synthesis fails.
        """
        if not keep:
            return await self._said(request, user_id)
        key = self._sound(request)
        if (kept := KEPT.get(key)) is not None:
            KEPT.move_to_end(key)
            return kept
        KEPT[key] = result = await self._said(request, user_id)
        if len(KEPT) > KEPT_MAX:
            KEPT.popitem(last=False)
        return result

    async def _said(self, request: SpeechRequest, user_id: str | None) -> SpeechResult:
        provider = await self._get_provider()

        logger.debug(
            f"Synthesizing speech ({len(request.text)} chars, "
            f"voice={request.voice or self.voice}) with {provider.provider_type.value}"
        )

        start_time = time.perf_counter()
        result: SpeechResult | None = None
        error_message: str | None = None
        success = True

        try:
            result = await provider.synthesize(self._configured(request))

            logger.debug(
                f"Synthesis complete: {len(result.audio)} bytes, "
                f"format={result.format.value}"
            )

            return result

        except Exception as e:
            success = False
            error_message = str(e)
            raise

        finally:
            latency_ms = int((time.perf_counter() - start_time) * 1000)
            await self._record_usage(
                input_characters=len(request.text),
                output_duration_seconds=result.duration_seconds if result else None,
                tokens=result.tokens if result else None,
                latency_ms=latency_ms,
                user_id=user_id,
                success=success,
                error_message=error_message,
            )

    async def synthesize_stream(
        self, request: SpeechRequest, user_id: str | None = None
    ) -> AsyncIterator[bytes]:
        """Stream synthesized audio, recorded like ``synthesize`` once the
        last chunk has gone (or the stream failed).

        Args:
            request: SpeechRequest containing text and synthesis options.
            user_id: Optional user identifier for usage tracking.

        Yields:
            Audio data chunks as bytes.

        Raises:
            RuntimeError: If synthesis fails.
        """
        from ..catalog import streams  # the catalog imports this package

        if not streams(self.model):
            # Whole (its tokens and length recorded as ``synthesize`` records
            # them): a realtime model's WAV, Gemini's.
            yield (await self.synthesize(request, user_id)).audio
            return
        provider = await self._get_provider()

        logger.debug(
            f"Streaming speech synthesis ({len(request.text)} chars) "
            f"with {provider.provider_type.value}"
        )

        start_time = time.perf_counter()
        error_message: str | None = None
        said = bytearray()
        try:
            async for chunk in provider.synthesize_stream(self._configured(request)):
                said += chunk
                yield chunk
        except Exception as e:
            error_message = str(e)
            raise
        finally:
            await self._record_usage(
                input_characters=len(request.text),
                output_duration_seconds=length.seconds(
                    bytes(said),
                    request.format or speech_format(self.provider_type, self.model),
                ),
                latency_ms=int((time.perf_counter() - start_time) * 1000),
                user_id=user_id,
                success=error_message is None,
                error_message=error_message,
            )

    def reset_provider(self) -> None:
        """Reset the provider instance.

        Call this after changing configuration to force re-initialization.
        """
        self._provider_instance = None

    async def validate(self) -> list[str]:
        """Validate the TTS configuration.

        Returns:
            List of validation error messages (empty if valid).
        """
        if self._settings:
            return await self._config.validation_errors(self._settings)
        return []

    async def is_available(self) -> bool:
        """Check if the configured TTS provider is available.

        Returns:
            True if the provider is properly configured and available.
        """
        if self._settings:
            return await self._config.is_available(self._settings)
        # Without settings, assume available (will fail at runtime if not)
        return True

    async def get_status(self) -> dict[str, Any]:
        """Get TTS service status information.

        Returns:
            Dictionary with provider type, model, voice, availability, and validation info.
        """
        errors = await self.validate()
        return {
            "provider": self.provider_type.value,
            "model": self.model,
            "voice": self.voice,
            "speed": self._config.speed,
            "initialized": self._provider_instance is not None,
            "available": len(errors) == 0,
            "errors": errors if errors else None,
        }

    async def _record_usage(
        self,
        input_characters: int,
        output_duration_seconds: float | None,
        latency_ms: int,
        user_id: str | None,
        success: bool,
        error_message: str | None,
        tokens: SpeechTokens | None = None,
    ) -> None:
        """The spoken reply's row in the usage ledger, priced at the
        catalog's rates (by the character, the second of speech, or a
        realtime model's tokens).
        Never fails the request."""
        try:
            from app.services.ai.domains.spend import recording as usage_recording
        except ImportError:
            # A project generated without a database has no ledger (and no
            # app.core.db at all). The recording call stays in the path so
            # the code is one shape everywhere; there is simply nowhere to
            # write, and a warning per request would be worse than silence.
            return
        await usage_recording.record_speech(
            usage_recording.TTS_ACTION,
            self.model,
            cost=await usage_recording.speech_cost(
                self.model,
                characters=input_characters,
                output_seconds=output_duration_seconds,
                tokens=tokens,
            ),
            seconds=output_duration_seconds,
            duration_ms=latency_ms,
            tokens=tokens,
            user_id=user_id,
            success=success,
            error_message=error_message,
        )
