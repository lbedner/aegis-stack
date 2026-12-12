"""Clips (``domains/voice/clips``): the voices a clone on Qwen3-TTS Base is
spoken in. Made from any voice saying the passage once, or from a file
with its words; each a voice of its own, renamed, and deleted only once no
profile speaks it."""

import io
from types import SimpleNamespace
from typing import Any
import wave

import pytest

pytest.importorskip(
    "app.services.ai.domains.voice.profiles", reason="no voice profiles"
)

from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from app.core.storage import get_storage  # noqa: E402
from app.services.ai.domains.voice import clips, profiles  # noqa: E402
from app.services.ai.domains.voice.catalog import get_voice  # noqa: E402
from app.services.ai.domains.voice.tts import cloning, server  # noqa: E402
from app.services.ai.domains.voice.tts import service as tts  # noqa: E402
from app.services.ai.domains.voice.tts.realtime import wav  # noqa: E402

LILY = "local_server:bf_lily"


def _wav(rate: int = 44_100) -> bytes:
    """A tenth of a second of silence, at a rate a file might come in."""
    return wav(b"\0\0" * (rate // 10), rate)


async def _lily(db: AsyncSession) -> Any:
    return await clips.cloned(db, SimpleNamespace(TTS_VOICE=LILY))


async def test_a_clip_is_a_voice_saying_the_passage_once(
    async_db_session: AsyncSession, clip_speech: list[Any]
) -> None:
    """Said before anything takes the write lock (a call to a speech
    engine), kept as Base takes a clip, named after the voice; a voice of
    its own, on Base alone."""
    made = await _lily(async_db_session)

    kept = await get_storage().get(made.key)
    assert kept is not None
    with wave.open(io.BytesIO(kept)) as wav:
        assert (wav.getnchannels(), wav.getframerate()) == (1, clips.RATE)
    assert clip_speech == [(LILY, cloning.PASSAGE, False)]
    assert (made.name, made.words, made.source) == ("bf_lily", cloning.PASSAGE, LILY)
    voice = get_voice(server.clip_voice(made.id))
    assert voice is not None
    assert (voice.name, voice.model_ids) == ("bf_lily", [server.QWEN_BASE])
    assert clips.origin(made).startswith("from bf_lily on ")


async def test_a_file_is_a_clip_saying_the_words_it_came_with(
    async_db_session: AsyncSession,
) -> None:
    made = await clips.made(
        async_db_session, " Gran ", _wav(8_000), "Hi  there,\nlove."
    )

    assert (made.name, made.words, made.source) == ("Gran", "Hi there, love.", "")
    assert clips.origin(made).startswith("uploaded ")


@pytest.mark.parametrize(
    ("name", "data", "words"),
    [("", _wav(), "Hi."), ("Gran", _wav(), " "), ("Gran", b"some notes", "Hi.")],
)
async def test_a_clip_needs_a_name_its_words_and_audio(
    async_db_session: AsyncSession, name: str, data: bytes, words: str
) -> None:
    with pytest.raises(clips.ClipError):
        await clips.made(async_db_session, name, data, words)


@pytest.mark.queryspy(allow_n_plus_one=True)  # two clips made in turn
async def test_only_an_uploaded_clips_words_change(
    async_db_session: AsyncSession, clip_speech: list[Any]
) -> None:
    """One made from a voice says the passage, whatever it is told; its
    clone's previews are said again after."""
    lily = await _lily(async_db_session)
    gran = await clips.made(async_db_session, "Gran", _wav(), "Hello.")
    heard = tts.Sound("mlx_audio", "", server.QWEN_BASE, server.clip_voice(gran.id), "")
    tts.KEPT[heard] = SimpleNamespace()  # type: ignore[assignment]

    lily = await clips.edit(async_db_session, lily.id, "Lily", "Something else.")
    gran = await clips.edit(async_db_session, gran.id, "", "Hello, love.")

    assert (lily.name, lily.words) == ("Lily", cloning.PASSAGE)
    assert (gran.name, gran.words) == ("Gran", "Hello, love.")
    assert server.CLIP_NAMES[lily.id] == ("Lily", LILY)
    assert heard not in tts.KEPT


@pytest.mark.queryspy(allow_n_plus_one=True)  # two clips made in turn
async def test_a_clip_a_profile_speaks_is_not_deleted(
    async_db_session: AsyncSession, clip_speech: list[Any]
) -> None:
    lily = await _lily(async_db_session)
    spare = await clips.made(async_db_session, "Spare", _wav(), "Hi.")
    await profiles.create(
        async_db_session,
        name="Lily",
        tts_provider="mlx_audio",
        tts_model=server.QWEN_BASE,
        voice=server.clip_voice(lily.id),
    )

    with pytest.raises(clips.ClipError, match="Lily"):
        await clips.remove(async_db_session, lily.id)
    assert await clips.remove(async_db_session, spare.id) == "Spare"
    assert [c.id for c in await clips.known(async_db_session)] == [lily.id]
    assert list(server.CLIP_NAMES) == [lily.id]
