"""A voice spoken on Qwen3-TTS's Base model (``server.CLIP``): the model
speaks no voice of its own, only one it is given a clip of. A clip is a row
(``VoiceClip``): its audio in the store by content, and the exact words
said in it, which Base needs beside it.

The clip goes in each request, inline: ``scripts/mlx_audio_host.py`` says why.
"""

import base64
from typing import Any

from app.core.db import get_async_session
from app.core.storage import get_storage
from app.services.ai.models.voice.clip import VoiceClip
from scripts.mlx_audio_host import INLINE

from .server import clip_of

# What a voice says for a clip made of it, said back with it: about ten
# seconds, as cloning guidance has it (longer than Qwen's three-second
# minimum clones better; much longer can stall it).
PASSAGE = (
    "Good morning. I've had a look through everything that came in "
    "overnight, and honestly, it's a fairly quiet day. Nothing that needs "
    "you before lunch."
)
# Each clip's audio by its key, read once a process: a key names its
# content, so it never changes.
# ponytail: never evicted (~0.4 MB a clip); an LRU if clips grow many.
CLIPS: dict[str, bytes] = {}


async def audio(key: str) -> bytes:
    """A clip's audio by its key (``LookupError`` where it is gone)."""
    if key not in CLIPS:
        if (found := await get_storage().get(key)) is None:
            raise LookupError(f"The clip's audio {key} is gone")
        CLIPS[key] = found
    return CLIPS[key]


async def reference(name: str) -> dict[str, Any]:
    """The fields a clip's line is said with: its audio inline, the words
    said in it, and its language (``LookupError`` for a clip gone)."""
    async with get_async_session(read_only=True) as db:
        clip = await db.get(VoiceClip, clip_of(name))
    if clip is None:
        raise LookupError(f"No clip {name}")
    data = base64.b64encode(await audio(clip.key)).decode()
    return {
        "ref_audio": f"{INLINE}{data}",
        "ref_text": clip.words,
        "lang_code": "english",
    }
