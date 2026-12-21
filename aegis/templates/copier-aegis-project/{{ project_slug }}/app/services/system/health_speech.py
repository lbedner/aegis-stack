"""The speech server the inference component tracks, as a health status:
up or down, and the voices and models it lists. It rides the inference
check (``health_inference``) as a sub-component, so ``health``,
``/health/detailed`` and the map carry it with the text engine. The
mlx-audio (here), hearing and embeddings servers ride it the same way
(``server_health``).
"""

from collections.abc import Callable
from typing import Any

from app.core import mlx_audio_server, speech_server
from app.core.config import settings
from app.core.formatting import counted
from app.core.speech_server import SpeechServerReading

from .models import ComponentStatus, ComponentStatusType


async def server_health(
    module: Any, said: Callable[[Any], tuple[ComponentStatusType, str]]
) -> ComponentStatus | None:
    """A server beside the text engine (``module``: its ``app.core`` one)
    as it answers now, a health status under its slug: ``said`` is the
    status its reading is and the line that says it. None where none is
    set."""
    url = module.reach(settings)
    if url is None:
        return None
    reading = await module.read(url)
    status, message = said(reading)
    return ComponentStatus(
        name=module.SLUG,
        status=status,
        message=message,
        response_time_ms=None,
        metadata=reading,
    )


def unreachable(called: str) -> tuple[ComponentStatusType, str]:
    """A server that does not answer, by what it is ``called``: one line
    for every server and the text engine, the one the CLI translates."""
    return ComponentStatusType.UNHEALTHY, f"{called} server not reachable"


def _said(reading: SpeechServerReading) -> tuple[ComponentStatusType, str]:
    """The status a reading is, and the line that says it."""
    if not reading.available:
        return unreachable("Speech")
    if not reading.voices:
        return ComponentStatusType.WARNING, "Speech server running but lists no voices"
    said = f"{speech_server.NAME} • {counted(len(reading.voices), 'voice')}"
    return ComponentStatusType.HEALTHY, said


def _mlx_audio_said(reading: SpeechServerReading) -> tuple[ComponentStatusType, str]:
    """mlx-audio's status and the line that says it: it lists the models
    it has loaded (none until a line is said) and no voices."""
    if not reading.available:
        return unreachable(mlx_audio_server.NAME)
    held = ", ".join(reading.models) or "nothing loaded"
    return ComponentStatusType.HEALTHY, f"{mlx_audio_server.NAME} • {held}"


async def check_mlx_audio_health() -> ComponentStatus | None:
    """mlx-audio at MLX_AUDIO_BASE_URL now; None where none is set."""
    return await server_health(mlx_audio_server, _mlx_audio_said)


async def check_speech_health() -> ComponentStatus | None:
    """The speech server at SPEECH_BASE_URL now; None where none is set."""
    return await server_health(speech_server, _said)
