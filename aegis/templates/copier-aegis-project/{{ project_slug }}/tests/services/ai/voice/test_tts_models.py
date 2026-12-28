"""Tests for TTS models."""

import pytest

from app.services.ai.domains.voice.models import (
    AudioFormat,
    ModelInfo,
    SpeechRequest,
    SpeechResult,
    SpeechTokens,
    TTSProvider,
)


def test_a_line_leaves_to_the_settings_what_it_does_not_say() -> None:
    """Its speed too: a default of 1.0 here is what kept TTS_SPEED from ever
    reaching the provider."""
    unset = SpeechRequest(text="Hello").model_dump(exclude={"text"})

    assert unset == dict.fromkeys(
        ("voice", "language", "speed", "instructions", "format")
    )


@pytest.mark.parametrize("speed", [0.25, 4.0])
def test_the_slowest_and_the_fastest_speed_are_taken(speed: float) -> None:
    assert SpeechRequest(text="Hello", speed=speed).speed == speed


@pytest.mark.parametrize("speed", [0.1, 5.0])
def test_a_speed_past_them_is_refused(speed: float) -> None:
    with pytest.raises(ValueError):
        SpeechRequest(text="Hello", speed=speed)


def test_speech_not_measured_has_no_length_or_tokens() -> None:
    """None, not zero: the ledger would price a length of nothing."""
    said = SpeechResult(
        audio=b"ID3", format=AudioFormat.MP3, provider=TTSProvider.OPENAI
    )

    assert (said.duration_seconds, said.tokens) == (None, None)
    assert said.media_type == "audio/mpeg"


def test_tokens_a_model_did_not_bill_cost_nothing() -> None:
    assert set(SpeechTokens().model_dump().values()) == {0}


@pytest.mark.parametrize(
    ("described", "note"),
    [
        ({}, ""),
        ({"description": "Fast."}, "Fast."),
        ({"description": "Fast.", "retires": "May 1"}, "Shuts down May 1; Fast."),
    ],
)
def test_a_model_going_away_says_when_first(
    described: dict[str, str], note: str
) -> None:
    model = ModelInfo(id="m", name="M", provider_id="openai", **described)

    assert model.note == note
