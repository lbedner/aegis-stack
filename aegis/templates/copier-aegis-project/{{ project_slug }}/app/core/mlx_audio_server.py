"""mlx-audio, a second speech server you run: Qwen3-TTS on a Mac's host
(``make mlx-audio``), at MLX_AUDIO_BASE_URL, beside the one SPEECH_SERVER
names. It is reached as that one is (``speech_server.reach``) and read
for its models alone; the inference component tracks it (its health, its
sampler, its row on Overseer > Inference) and ai[voice] speaks through it.
"""

from typing import Any

from app.core import speech_server
from app.core.speech_server import SpeechServerReading

NAME = "mlx-audio"
# Its id among the engines; ai[voice] maps its provider to it (``SERVED``).
SLUG = "mlx_audio"
SETTING = "MLX_AUDIO_BASE_URL"
# Where it serves when the setting names no port (``inference mlx-audio``).
PORT = 8881
ADD = "make mlx-audio"
HOW_TO_ADD = (
    "On a Mac (Apple silicon): serve it there and set "
    f"{SETTING}=http://host.docker.internal:{PORT}/v1 in .env"
)


def reach(settings: Any) -> str | None:
    """Its address as this process reaches it; None where none is set."""
    return speech_server.reach(settings, SETTING)


async def read(url: str) -> SpeechServerReading:
    """The server at ``url`` as it answers now: the models it lists (the
    ones it has loaded) and nothing else. It refuses a voice listing that
    names no model, and has none of Kokoro-FastAPI's report routes."""
    return await speech_server.read_listed(url, SpeechServerReading)


def unanswered(url: str) -> str:
    """What to do where nothing answered at ``url``."""
    return speech_server.unanswered(url, NAME, SETTING)
