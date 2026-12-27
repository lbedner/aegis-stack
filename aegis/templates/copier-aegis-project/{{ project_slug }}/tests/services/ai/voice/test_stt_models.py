"""Tests for STT models."""

from typing import Any

from pydantic import BaseModel
import pytest

from app.services.ai.domains.voice.models import (
    MEDIA_TYPES,
    AudioFormat,
    AudioInput,
    STTProvider,
    TranscriptionResult,
    TranscriptionSegment,
    VoiceChatResponse,
)


@pytest.mark.parametrize(
    ("filename", "taken_as"),
    [
        ("clip.wav", AudioFormat.WAV),
        ("CLIP.MP3", AudioFormat.MP3),
        ("memo.of.may.m4a", AudioFormat.M4A),
        ("mic.webm", AudioFormat.WEBM),
        ("notes.txt", None),
        ("", None),
        (None, None),
    ],
)
def test_a_files_name_says_its_format(
    filename: str | None, taken_as: AudioFormat | None
) -> None:
    assert AudioFormat.of(filename) == taken_as


def test_every_format_is_a_file_extension_and_has_a_media_type() -> None:
    assert [AudioFormat.of(f"x.{one.value}") for one in AudioFormat] == [*AudioFormat]
    assert set(MEDIA_TYPES) == set(AudioFormat)


HEARD = TranscriptionResult(text="Hi", provider=STTProvider.OPENAI_WHISPER)


@pytest.mark.parametrize(
    ("made", "unsaid"),
    [
        (
            AudioInput(content=b"RIFF"),
            {
                "format": AudioFormat.WAV,
                "sample_rate": None,
                "language": None,  # heard, not assumed
                "prompt": None,
                "duration_seconds": None,
            },
        ),
        (TranscriptionSegment(text="Hi", start=0.0, end=0.2), {"confidence": None}),
        (
            HEARD,
            dict.fromkeys(("language", "duration_seconds", "confidence", "segments")),
        ),
        (
            VoiceChatResponse(
                transcription=HEARD, full_response="Hi.", voice_response="Hi."
            ),
            {"conversation_id": None, "audio_response": None},
        ),
    ],
    ids=lambda given: type(given).__name__ if isinstance(given, BaseModel) else "",
)
def test_what_is_not_known_is_left_unsaid(
    made: BaseModel, unsaid: dict[str, Any]
) -> None:
    assert made.model_dump(exclude=made.model_fields_set) == unsaid
