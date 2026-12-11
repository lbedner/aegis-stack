"""A voice cloned on Qwen3-TTS's Base model (``server.CLONED``): the model
speaks no voice of its own, only one it is given a clip of. The clip is
the source voice (a Kokoro voice or blend) saying ``PASSAGE``, rendered
once. Saved (``kept``), the very clip heard goes in the store and its key
in the voice's id: the source does not say a line the same way twice, so
a second render would be a slightly different voice.

The clip goes in each request, inline: ``scripts/mlx_audio_host.py`` says why.
"""

import base64
from typing import Any

from app.core.storage import get_storage
from scripts.mlx_audio_host import INLINE

from ..models import AudioFormat, SpeechRequest, server_url
from .server import cloned_from, served_as, server_of

# What the source says for its clip, said back with it: about ten
# seconds, as cloning guidance has it (longer than Qwen's three-second
# minimum clones better; much longer can stall it).
PASSAGE = (
    "Good morning. I've had a look through everything that came in "
    "overnight, and honestly, it's a fairly quiet day. Nothing that needs "
    "you before lunch."
)
# Each clip by its key, or by its source while unsaved: rendered or read
# once a process.
# ponytail: never evicted (~0.5 MB a source previewed); an LRU if a long
# designer session makes that show.
CLIPS: dict[str, bytes] = {}


async def render(source: str) -> bytes:
    """``source`` saying the passage, on its own server, as a WAV."""
    from app.core.config import settings

    from .providers import get_tts_provider

    spoken = server_of(source)
    if spoken is None:  # refused as a voice (``voice_of``): not said
        raise ValueError(f"{source} is not on a speech server that can be cloned")
    provider = get_tts_provider(
        spoken.provider,
        server_url=server_url(spoken.provider, settings),
        server=settings.SPEECH_SERVER,
    )
    request = SpeechRequest(text=PASSAGE, voice=source, format=AudioFormat.WAV)
    return (await provider.synthesize(request)).audio


async def clip(name: str) -> bytes:
    """A clone's clip: the kept one where it was saved (``LookupError``
    where it is gone: a new render would be another voice under its
    name), else its source's render (the one heard until it is)."""
    source, key = cloned_from(name)
    held = key or source
    if held not in CLIPS:
        if not key:
            CLIPS[held] = await render(source)
        elif (found := await get_storage().get(key)) is None:
            raise LookupError(f"The clip {name} was cloned from is gone")
        else:
            CLIPS[held] = found
    return CLIPS[held]


async def reference(name: str) -> dict[str, Any]:
    """The fields a clone's line is said with: its clip inline, what the
    clip says, and its language (the passage's)."""
    data = base64.b64encode(await clip(name)).decode()
    return {
        "ref_audio": f"{INLINE}{data}",
        "ref_text": PASSAGE,
        "lang_code": "english",
    }


async def kept(voice_id: str) -> str:
    """``voice_id`` as saved: a clone with the clip it was heard with put
    in the store, its key in its id; any other voice as it is."""
    name = served_as(voice_id)
    source, key = cloned_from(name)
    if not source or key:
        return voice_id
    data = await clip(name)
    key = await get_storage().put(data, content_type="audio/wav")
    CLIPS[key] = data
    return f"{voice_id}@{key}"
