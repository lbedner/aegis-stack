"""Tests for voice catalog functions."""

from collections.abc import Callable
from typing import Any

import pytest

from app.services.ai.domains.voice import (
    OpenAIVoice,
    STTProvider,
    TTSProvider,
    get_current_voice_config,
    get_stt_models,
    get_stt_providers,
    get_tts_models,
    get_tts_providers,
    get_tts_voices,
    get_voice,
    speaking_model,
)
from app.services.ai.domains.voice.models import DEFAULT_TTS_MODEL
from tests._voice_settings import voice_settings

Listing = Callable[..., list[Any]]


@pytest.mark.parametrize(
    "listing",
    [
        get_tts_providers,
        get_tts_models,
        get_tts_voices,
        get_stt_providers,
        get_stt_models,
    ],
)
def test_a_caller_that_changes_its_list_leaves_the_catalog_as_it_was(
    listing: Listing,
) -> None:
    whole = listing()

    listing().clear()

    assert whole and listing() == whole


@pytest.mark.parametrize(
    ("listing", "kind", "known"),
    [(get_tts_providers, "tts", TTSProvider), (get_stt_providers, "stt", STTProvider)],
)
def test_every_provider_there_is_is_listed_under_its_kind(
    listing: Listing, kind: str, known: type[TTSProvider] | type[STTProvider]
) -> None:
    assert {(p.id, p.type) for p in listing()} == {(p.value, kind) for p in known}


@pytest.mark.parametrize(
    ("listing", "provider"),
    [
        (get_tts_models, "openai"),
        (get_tts_voices, "openai"),
        (get_stt_models, "openai_whisper"),
        (get_stt_models, "groq_whisper"),
    ],
)
def test_one_providers_are_listed_and_no_others(
    listing: Listing, provider: str
) -> None:
    found = listing(provider)

    assert found and found == [x for x in listing() if x.provider_id == provider]
    assert listing("invalid_provider") == []


def test_voices_are_narrowed_by_the_model_that_speaks_them() -> None:
    spoken = [v for v in get_tts_voices() if "tts-1" in v.model_ids]

    assert spoken and get_tts_voices(model_id="tts-1") == spoken
    assert get_tts_voices("openai", "tts-1") == spoken  # OpenAI's alone
    assert get_tts_voices("gemini", "tts-1") == []
    assert get_tts_voices(model_id="invalid_model") == []


def test_every_openai_voice_is_found_by_its_id() -> None:
    names = {voice.name.lower(): voice.name.title() for voice in OpenAIVoice}

    assert {v.id: v.name for v in get_tts_voices("openai")} == names
    assert {"alloy", "echo", "fable", "onyx", "nova", "shimmer"} <= names.keys()
    assert all(get_voice(v.id) == v for v in get_tts_voices("openai"))
    assert get_voice("invalid_voice_id") is None


OUT_OF_THE_BOX = {
    "tts_provider": "openai",
    "tts_model": DEFAULT_TTS_MODEL,
    "tts_voice": "alloy",
    "tts_speed": 1.0,
    "tts_instructions": None,
    "stt_provider": "openai_whisper",
    "stt_model": "whisper-1",
    "stt_language": None,
}


@pytest.mark.parametrize(
    ("settings", "used"),
    [
        (object(), OUT_OF_THE_BOX),  # settings with none of them
        (
            voice_settings(TTS_PROVIDER=None, TTS_SPEED=None, STT_PROVIDER=None),
            OUT_OF_THE_BOX,
        ),
        (
            voice_settings(
                TTS_MODEL="tts-1-hd",
                TTS_VOICE="echo",
                TTS_SPEED=0.8,
                TTS_INSTRUCTIONS="Warmly.",
                STT_PROVIDER="groq_whisper",
                STT_MODEL="whisper-large-v3",
                STT_LANGUAGE="en",
            ),
            {
                "tts_provider": "openai",
                "tts_model": "tts-1-hd",
                "tts_voice": "echo",
                "tts_speed": 0.8,
                "tts_instructions": "Warmly.",
                "stt_provider": "groq_whisper",
                "stt_model": "whisper-large-v3",
                "stt_language": "en",
            },
        ),
    ],
    ids=["none", "empty", "all"],
)
def test_the_voice_in_use_is_what_the_settings_say(
    settings: object, used: dict[str, Any]
) -> None:
    assert get_current_voice_config(settings) == used


class TestEveryVoiceSpeaks:
    """A voice is offered only with a model of its own provider that
    speaks it: one with none would be a play button that fails."""

    def test_every_voice_names_models_of_its_provider(self) -> None:
        for voice in get_tts_voices():
            models = {m.id for m in get_tts_models(voice.provider_id)}
            assert voice.model_ids and set(voice.model_ids) <= models, voice.id

    def test_gemini_speaks_its_own_voices(self) -> None:
        voices = get_tts_voices(TTSProvider.GEMINI.value)

        assert len(voices) == 30
        assert get_voice("Kore") in voices
        # The current pair: the 2.5 previews are open only to past users.
        assert {m.id for m in get_tts_models(TTSProvider.GEMINI.value)} == {
            "gemini-3.8-flash-tts",
            "gemini-3.8-flash-lite-tts",
        }

    def test_a_voice_is_spoken_on_a_model_that_speaks_it(self) -> None:
        assert speaking_model("alloy", "tts-1") == "tts-1"
        assert speaking_model("marin", "tts-1") == "gpt-realtime-2.1-mini"
        # Realtime does not speak fable, nova or onyx: theirs is the old model.
        assert speaking_model("fable", None) == "gpt-4o-mini-tts"
        assert speaking_model("Kore", "tts-1") == "gemini-3.8-flash-tts"


class TestEveryVoiceIsDescribed:
    """The voice designer filters by gender and tone: a voice without
    either could never be picked. Kokoro names no tone, so its voices are
    found by gender and accent alone."""

    def test_every_voice_has_a_gender_and_a_tone(self) -> None:
        for voice in get_tts_voices():
            assert voice.gender in ("female", "male", "neutral"), voice.id
            assert voice.tone or voice.id.startswith(TTSProvider.LOCAL_SERVER), voice.id


class TestWhatEachModelSteers:
    """A model's delivery instructions steer what its provider says they
    do: OpenAI's gpt-4o voices take the accent among them; Gemini's take
    style but leave the accent to the voice; tts-1 takes none."""

    def test_openai_steers_the_accent_gemini_leaves_it_to_the_voice(self) -> None:
        from app.services.ai.domains.voice.catalog import steers

        assert "accent" in steers("gpt-4o-mini-tts")
        assert steers("gemini-3.8-flash-tts") and "accent" not in steers(
            "gemini-3.8-flash-tts"
        )
        assert steers("tts-1") == []

    def test_every_audio_speech_model_is_marked_deprecated(self) -> None:
        deprecated = {m.id for m in get_tts_models() if m.retires}

        # OpenAI shuts every /v1/audio/speech model down on Jan 6, 2027.
        assert deprecated == {
            "tts-1",
            "tts-1-hd",
            "gpt-4o-mini-tts",
            "gpt-4o-mini-tts-2025-03-20",
            "gpt-4o-mini-tts-2025-12-15",
        }

    def test_realtime_is_openais_speech_model_now(self) -> None:
        from app.services.ai.domains.voice.catalog import steers

        assert DEFAULT_TTS_MODEL == "gpt-realtime-2.1-mini"
        assert "accent" in steers(DEFAULT_TTS_MODEL)
        spoken = {v.id for v in get_tts_voices(model_id=DEFAULT_TTS_MODEL)}
        assert {"marin", "cedar", "alloy"} <= spoken
        assert not {"fable", "nova", "onyx"} & spoken

    def test_every_openai_voice_says_its_accent(self) -> None:
        voices = get_tts_voices(TTSProvider.OPENAI.value)

        assert all(v.accent for v in voices)
        assert get_voice("fable").accent == "British"


class TestWhatSpeedEachModelTakes:
    """The speed slider offers what the model takes: the Realtime API up to
    1.5, the speech endpoint up to 4, Gemini none at all."""

    def test_each_model_says_its_speeds(self) -> None:
        from app.services.ai.domains.voice.catalog import speeds

        assert speeds("gpt-realtime-2.1-mini") == (0.25, 1.5)
        assert speeds("gpt-4o-mini-tts") == (0.25, 4.0)
        assert speeds("gemini-3.8-flash-tts") is None


class TestAccentsByLanguage:
    """Accents are offered grouped by language: Gemini's library brings
    some fifty, most of them English."""

    def test_an_accent_falls_in_its_language(self) -> None:
        from app.services.ai.domains.voice.traits import language_of

        assert language_of("Glasgow English") == "English"
        assert language_of("Midwest") == "English"  # a US region
        assert language_of("General American") == "English"
        assert language_of("Modern Standard Arabic") == "Arabic"
        assert language_of("German") == "German"

    def test_openai_and_gemini_name_american_alike(self) -> None:
        assert get_voice("marin").accent == "General American"
        assert get_voice("Kore").accent == "General American"
        assert get_voice("fable").accent == "British"
