"""Speech settings for ai[voice], kept out of config.py's size budget.

``Settings`` inherits these, so they read as ``settings.STT_MODEL`` and load
from ``.env`` like every other setting.
"""

from typing import Any, Literal

from pydantic import Field

from app.core.speech_settings import SpeechServerSettings

# The speech speed the TTS API accepts, and the longest quiet before a
# live call checks in: every model, form and profile bounds by these.
TTS_SPEED_MIN, TTS_SPEED_MAX = 0.25, 4.0
LIVE_IDLE_MAX_SECONDS = 600


# How the answer to a mic turn comes back, and what plays while the assistant
# works: the values the settings, a profile and its form all take. "live"
# reads each sentence out as soon as it is complete, narration included;
# "answer" the settled answer, once; "text" only writes it, the mic
# dictating. The first two are ``HEARD``: answered at the call length.
Reply = Literal["live", "answer", "text"]
HEARD: frozenset[str] = frozenset({"live", "answer"})
WorkingSound = Literal["typing", "papers", "desk", "none"]


class VoiceSettings(SpeechServerSettings):
    # Speech-to-Text (STT) Configuration
    # Provider: an STTProvider value (app/services/ai/domains/voice/models.py)
    STT_PROVIDER: str = "openai_whisper"  # Default to OpenAI Whisper API
    STT_MODEL: str | None = None  # Model name/size (provider-specific, None = default)
    STT_LANGUAGE: str | None = None  # ISO 639-1 language code (None = auto-detect)

    # Text-to-Speech (TTS) Configuration
    # Provider: a TTSProvider value (app/services/ai/domains/voice/models.py)
    TTS_PROVIDER: str = "openai"  # Default to OpenAI TTS API
    TTS_MODEL: str | None = (
        None  # Model: tts-1 (fast), tts-1-hd (quality). None = default
    )
    # Her voice, one of TTS_PROVIDER's (None: its default); a live call on
    # that provider's vendor speaks it too (``live_engines.call_voice``).
    TTS_VOICE: str | None = None
    # The profile those are, by name, where one is applied (None: .env's
    # voice speaks): what a call says cannot speak when its engine stops.
    VOICE_PROFILE: str | None = None
    # Sent to the model as ``speed`` (it used to be read and never sent).
    TTS_SPEED: float = Field(default=1.0, ge=TTS_SPEED_MIN, le=TTS_SPEED_MAX)
    # How it is said, as a voice's text written by hand: sent as is when no
    # choices are picked (``TTS_DELIVERY``). In .env, a first voice's text.
    TTS_INSTRUCTIONS: str | None = None
    # The voice's choices (``delivery.Delivery``), put together for the
    # model that speaks them (``delivery.spoken_by``); how she words things
    # goes to the model that writes what she says.
    TTS_DELIVERY: dict[str, Any] | None = None

    # Which speech server is at SPEECH_BASE_URL (``SpeechServerSettings``)
    # says what it is asked (``tts/server.py`` SERVERS).
    SPEECH_SERVER: Literal["kokoro_fastapi"] = "kokoro_fastapi"

    # How a mic turn's answer comes back (``Reply``).
    VOICE_REPLY: Reply = "live"
    # What plays while the assistant works and has said nothing yet: soft
    # generated key taps ("typing"), or nothing. Narrating its tool calls
    # instead ran behind its own answer.
    VOICE_WORKING_SOUND: WorkingSound = "typing"
    # Seconds of quiet on a live call before the assistant checks in (0:
    # never); what follows is call-state.js. A live call bills while it is
    # open, silence included.
    VOICE_LIVE_IDLE_SECONDS: int = Field(default=30, ge=0, le=LIVE_IDLE_MAX_SECONDS)
    # The engine a live call runs on: a key in voice/live_engines.py.
    VOICE_LIVE_ENGINE: str = "gemini-live"
    # Voice profile names an app's own users may pick (empty: nobody picks).
    AI_USER_VOICES: list[str] = []


def setting_default(name: str) -> Any:
    """A voice setting's own default, for what starts where ``.env`` would
    (a voice profile's columns, the default live engine)."""
    return VoiceSettings.model_fields[name].default
