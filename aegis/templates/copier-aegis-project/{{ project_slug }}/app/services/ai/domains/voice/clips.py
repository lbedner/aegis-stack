"""Clips (``VoiceClip``): the voices a clone on Qwen3-TTS Base is spoken in
(``tts.cloning``). A clip is made from any voice, which says the passage
once in the delivery chosen for it (a designed voice frozen so), or from a
file the owner uploads with the words said in it. Each is a voice of its
own (``clip_voice``) any profile can pick, named, renamed, and
deleted once no profile speaks it.
"""

import asyncio
import io
from typing import Any

from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import release_lock
from app.core.storage import get_storage
from app.services.ai.models.voice.clip import VoiceClip

from . import queries
from .catalog import get_tts_providers, get_voice
from .models import SpeechRequest
from .tts import cloning, server
from .tts.server import clip_voice
from .tts.service import TTSService, forget

# The rate a clip is kept at: Base's own.
RATE = 24_000


class ClipError(ValueError):
    """A clip refused: gone, unnamed, unreadable, or still spoken."""


def to_wav(data: bytes) -> bytes:
    """Any audio as a mono 16-bit WAV at Base's rate, the one way a clip is
    kept (``ClipError`` for what is no audio)."""
    import av

    out = io.BytesIO()
    try:
        with av.open(io.BytesIO(data)) as found, av.open(out, "w", "wav") as wav:
            stream: Any = wav.add_stream("pcm_s16le", rate=RATE, layout="mono")
            resample = av.AudioResampler(format="s16", layout="mono", rate=RATE)
            for frame in [*found.decode(audio=0), None]:
                for part in resample.resample(frame):
                    wav.mux(stream.encode(part))
            wav.mux(stream.encode(None))
    except (av.FFmpegError, IndexError) as exc:
        raise ClipError("That file is not audio that can be read") from exc
    return out.getvalue()


def origin(clip: VoiceClip) -> str:
    """Where a clip came from, as a reader is told: "from bf_lily on
    Kokoro-FastAPI", "uploaded 2026-12-08"."""
    if not clip.source:
        return f"uploaded {clip.created_at:%Y-%m-%d}"
    voice = get_voice(clip.source)
    if voice is None:
        return f"from {clip.source}"
    on = {p.id: p.name for p in get_tts_providers()}.get(voice.provider_id)
    return f"from {voice.name} on {on}" if on else f"from {voice.name}"


async def known(db: AsyncSession) -> list[VoiceClip]:
    """Every clip by name, its names kept for the catalog
    (``server.CLIP_NAMES``)."""
    rows = await queries.clips(db)
    server.CLIP_NAMES.clear()
    server.CLIP_NAMES.update({r.id: (r.name, r.source) for r in rows if r.id})
    return rows


def _named(clip: VoiceClip) -> None:
    """A clip just written, named for the catalog without reading the rest."""
    if clip.id is not None:
        server.CLIP_NAMES[clip.id] = (clip.name, clip.source)


async def users(db: AsyncSession) -> dict[str, list[str]]:
    """The profiles speaking each clip, by the clip's voice id."""
    found: dict[str, list[str]] = {}
    for voice, name in await queries.profiles_speaking(db, server.CLIP_PREFIX):
        found.setdefault(voice, []).append(name)
    return found


def _tidy(words: str) -> str:
    """Words as a clip keeps them: one line, single spaces."""
    return " ".join(words.split())


async def _saved(db: AsyncSession, clip: VoiceClip) -> VoiceClip:
    """``clip`` written, named, and its clone's previews said again (its
    words or, under an id used before, its audio may differ)."""
    db.add(clip)
    await db.commit()
    _named(clip)
    if clip.id is not None:
        forget(clip_voice(clip.id))
    return clip


async def made(
    db: AsyncSession, name: str, data: bytes, words: str, source: str = ""
) -> VoiceClip:
    """A clip of ``data`` (any audio), saying ``words``, from ``source`` (a
    voice's id; "" for a file uploaded). Its audio converted off the event
    loop: a long upload takes a while."""
    name, words = name.strip(), _tidy(words)
    if not name or not words:
        raise ClipError("A clip needs a name and the words said in it")
    wav = await asyncio.to_thread(to_wav, data)
    key = await get_storage().put(wav, content_type="audio/wav")
    return await _saved(db, VoiceClip(name=name, key=key, words=words, source=source))


async def cloned(db: AsyncSession, voice_settings: Any) -> VoiceClip:
    """A clip of the voice ``voice_settings`` speak (``design.design_settings``)
    saying the passage once, named after it. Said before anything is read:
    a write lock taken first would hold every writer behind the call."""
    voice_id = voice_settings.TTS_VOICE
    said = await TTSService(voice_settings).synthesize(
        SpeechRequest(text=cloning.PASSAGE, voice=voice_id)
    )
    voice = get_voice(voice_id)
    return await made(
        db, voice.name if voice else voice_id, said.audio, cloning.PASSAGE, voice_id
    )


async def _clip(db: AsyncSession, clip_id: int) -> VoiceClip:
    if (clip := await db.get(VoiceClip, clip_id)) is None:
        raise ClipError("That clip is gone")
    return clip


async def edit(db: AsyncSession, clip_id: int, name: str, words: str) -> VoiceClip:
    """Clip ``clip_id`` renamed; its words changed where it was uploaded
    (one made from a voice says the passage, whatever it is told)."""
    clip = await _clip(db, clip_id)
    clip.name = name.strip() or clip.name
    if not clip.source and words.strip():
        clip.words = _tidy(words)
    return await _saved(db, clip)


async def remove(db: AsyncSession, clip_id: int) -> str:
    """Clip ``clip_id`` deleted, its name said; refused while a profile
    speaks it. Its audio stays in the store: a key is shared by content."""
    clip = await _clip(db, clip_id)
    if speaking := await queries.profiles_on(db, clip_voice(clip_id)):
        raise ClipError(f"{clip.name} is spoken by {', '.join(speaking)}")
    await db.delete(clip)
    await db.commit()
    server.CLIP_NAMES.pop(clip_id, None)
    forget(clip_voice(clip_id))
    return clip.name


async def heard(db: AsyncSession, clip_id: int) -> bytes:
    """Clip ``clip_id``'s own audio, read from the store with no lock held."""
    key = (await _clip(db, clip_id)).key
    await release_lock(db)
    return await cloning.audio(key)
