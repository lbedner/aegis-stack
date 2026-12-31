"""Gemini's voice library (``library``): its voices beyond the 30 prebuilt
ones, regional accents among them, listed with its key and kept."""

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from app.services.ai.domains.voice import library
from app.services.ai.domains.voice.catalog import get_voice


def _voice(voice_id: str, name: str = "Bob", **said: str | None) -> Any:
    """A voice as Gemini's library lists one."""
    told = {"gender": "MALE", "accent": "Dublin English", "persona": None}
    told |= {"description": "Easy"}
    return SimpleNamespace(id=voice_id, display_name=name, **(told | said))


BOB = _voice("voice_en_ie_bob")


@pytest.fixture(autouse=True)
def _forget() -> Any:
    library.KEPT.clear()
    library.TRIED.clear()
    yield
    library.KEPT.clear()
    library.TRIED.clear()
    library.LOADING.clear()


def _client(voices: Any) -> Any:
    return SimpleNamespace(aio=SimpleNamespace(voices=SimpleNamespace(list=voices)))


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Gemini's voice list, given a page at a time (an exception raised
    instead)."""

    def answer(*pages: Any) -> None:
        async def voices(page_token: str | None = None, **kwargs: Any) -> Any:
            if isinstance(pages[0], Exception):
                raise pages[0]
            at = int(page_token or 0)
            last = at == len(pages) - 1
            return SimpleNamespace(
                voices=pages[at], next_page_token=None if last else str(at + 1)
            )

        monkeypatch.setattr(library, "_client", lambda key: _client(voices))

    return answer


async def test_the_library_is_read_page_by_page_beyond_the_prebuilt(
    answers: Callable[..., None],
) -> None:
    """The library runs to thousands of voices over many pages: every page
    is read, the prebuilt 30 left as they are, listed again under their own
    ids or lowercase ones."""
    amelia = _voice("voice_en_gb_amelia", "Amelia", gender="FEMALE", accent="British")
    answers([amelia, _voice("Kore"), _voice("kore")], [BOB])

    await library.fill("k")

    assert set(library.KEPT) == {"voice_en_gb_amelia", "voice_en_ie_bob"}
    kept = get_voice("voice_en_gb_amelia")
    assert kept is not None
    assert (kept.name, kept.gender, kept.accent) == ("Amelia", "female", "British")
    assert "gemini-3.8-flash-tts" in kept.model_ids


async def test_asking_never_waits_on_the_library(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its first answer takes seconds: a page drawing the voices gets what
    is in so far, the library loading behind it, asked for once."""
    asked: list[str] = []
    answered = asyncio.Event()

    def client(key: str) -> Any:
        asked.append(key)

        async def voices(**kwargs: Any) -> Any:
            await answered.wait()
            return SimpleNamespace(voices=[BOB], next_page_token=None)

        return _client(voices)

    monkeypatch.setattr(library, "_client", client)

    first = await asyncio.wait_for(library.gemini_library("k"), 1)
    again = await asyncio.wait_for(library.gemini_library("k"), 1)
    answered.set()
    await asyncio.gather(*library.LOADING)

    assert first == again == [] and asked == ["k"]
    assert "voice_en_ie_bob" in library.KEPT


async def test_a_library_that_cannot_be_read_is_none_and_said(
    answers: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[str] = []
    answers(RuntimeError("no"))
    monkeypatch.setattr(
        library.logger, "exception", lambda said, *a, **k: logged.append(said)
    )

    await library.fill("k")

    assert library.KEPT == {} and len(logged) == 1


async def test_a_library_voices_tone_is_the_one_its_description_says(
    answers: Callable[..., None],
) -> None:
    """The library gives a persona where a tone would be."""
    soft = "Soft, calm, and soothing voice with a higher pitch."
    warm = "43-year-old Lawyer. Voice is warm and engaging."
    answers(
        [
            _voice("voice_x", persona="Storyteller & Narrator", description=soft),
            _voice("voice_y", persona="High-Trust Advisor", description=warm),
        ]
    )

    await library.fill("k")

    tones = {voice_id: voice.tone for voice_id, voice in library.KEPT.items()}
    assert tones == {"voice_x": "Soft", "voice_y": "Warm"}
