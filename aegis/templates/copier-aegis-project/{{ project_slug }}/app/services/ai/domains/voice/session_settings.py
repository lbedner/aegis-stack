"""A live call's session settings, for its provider (``realtime_calls``):
the voice it speaks, its speed, how it hears turns, and its reply cap."""

from typing import Any

from app.services.ai.domains.voice import delivery
from app.services.ai.domains.voice.live_engines import call_voice, is_gpt_live, paces

# What OpenAI transcribes the caller's side with: a saved turn needs both
# sides, and only OpenAI's realtime models need asking.
INPUT_TRANSCRIPTION = "gpt-4o-mini-transcribe"
# How fast OpenAI's realtime models will speak (``openai_output_speed``).
OPENAI_SPEEDS = (0.25, 1.5)


def session_settings(
    model: str,
    voice: Any,
    max_output_tokens: int | None,
    instructions: str | None = None,
    chained: bool = False,
    steering: list[str] | None = None,
    temperature: float | None = None,
) -> dict[str, Any]:
    """The session's settings for its provider (a chain's: its reply cap and
    the agent's ``temperature``, which a hosted model is not sent). Each
    speaks hers where its vendor is her engine (``voice``: settings sounding as
    the active voice), else its own; at the voice's speed where the engine's row
    says it steers one (``steering``), and OpenAI's transcribing the caller
    only when asked (Gemini does by default)."""
    if chained:  # it hears and speaks in the voice's own models
        settings: dict[str, Any] = {}
        if max_output_tokens:
            settings["max_tokens"] = max_output_tokens
        if temperature is not None:  # 0.0 is a temperature
            settings["temperature"] = temperature
        return settings
    settings = {}
    speaks = call_voice(model, voice.TTS_PROVIDER, voice.TTS_VOICE)
    if model.startswith("openai:"):
        if speaks:
            settings["openai_voice"] = speaks
        if is_gpt_live(model):
            # GPT-Live's voice takes the call manners, when to hand off and the
            # running summary (``realtime_for``); its thread rides as past turns,
            # the agent's prompt is the backend's. It transcribes itself.
            if instructions:
                settings["openai_live_instructions"] = instructions
            return settings
        settings["input_transcription_model"] = INPUT_TRANSCRIPTION
        if paces(model, steering):  # its row says it takes her speed
            low, high = OPENAI_SPEEDS
            settings["openai_output_speed"] = min(max(voice.TTS_SPEED, low), high)
        # Sounds took its turn: a laptop's keys and room set off the default
        # detector, so it answered noise with "what's next?" and cut in on a
        # pause mid-thought. Noise filtered for a laptop mic, and a turn
        # that ends when the thought does.
        settings["openai_input_noise_reduction"] = "far_field"
        settings["openai_turn_detection"] = {"type": "semantic_vad", "eagerness": "low"}
    if model.startswith("google:"):
        # Her voice; an accent holds only in its locale (en-US otherwise).
        local = delivery.locale(voice) if "locale" in (steering or []) else None
        picks = {"google_voice": speaks, "google_language_code": local}
        settings |= {name: value for name, value in picks.items() if value}
        # Background talk (a TV in the room) held Gemini's turn open with
        # its default detector: stricter about what STARTS a turn, quicker
        # to END one - but not on a breath mid-thought (Google's advice
        # against cutting in is 500-800ms of silence). Gemini has no noise
        # filter to set; the strict start is its defence against noise.
        settings["google_vad"] = {
            "start_sensitivity": "low",
            "end_sensitivity": "high",
            "silence_duration_ms": 800,
        }
    if max_output_tokens:
        settings["max_tokens"] = max_output_tokens
    return settings
