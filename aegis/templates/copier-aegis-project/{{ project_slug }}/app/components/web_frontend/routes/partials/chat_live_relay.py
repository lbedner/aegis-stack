"""What the page of a live call (``chat_live``) is told: what it shows
of each event, each stage of a local call, and her voice stopping."""

from collections.abc import Iterator
import contextlib
from typing import Any

from fastapi import WebSocket
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartEndEvent,
    PartStartEvent,
    RealtimeInputSpeechEndEvent,
    RealtimeInputSpeechStartEvent,
    RealtimeResponseInterruptedEvent,
    RealtimeTurnCompleteEvent,
    SpeechPart,
    SpeechPartDelta,
    ToolReturnPart,
)

from app.core.chat_transcript import trace_label
from app.core.concurrency import background
from app.services.ai.service import (
    call_notices,
    call_stages,
    realtime_calls,
)
from app.services.ai.service.trace import record_tool_call


async def send(ws: WebSocket, message: dict[str, Any]) -> None:
    try:
        await ws.send_json(message)
    except Exception:  # the page hung up first
        return


def working(step: str | None) -> dict[str, Any]:
    """A step of her turn for the page (its status line and trail), or
    None: her turn is done."""
    return {"type": "done"} if step is None else {"type": "working", "label": step}


async def tell(ws: WebSocket, event: Any) -> None:
    """What the page shows of an event, if anything: her voice too, so it
    reaches the page in step with her words (mentions.js lights what she
    names as its audio plays)."""
    said: dict[str, Any] | None = None
    hers = (
        event.delta
        if isinstance(event, PartDeltaEvent)
        and isinstance(event.delta, SpeechPartDelta)
        and event.delta.speaker == "assistant"
        else None
    )
    if hers and hers.audio_chunk:
        await ws.send_bytes(hers.audio_chunk)
    if isinstance(event, RealtimeResponseInterruptedEvent):
        said = {"type": "interrupted"}  # drop what has not been played
    elif isinstance(event, RealtimeInputSpeechStartEvent):
        # OpenAI and xAI hear you start before any word is transcribed (a
        # transcript comes once you stop): you talking is never quiet.
        said = {"type": "onset"}
    elif isinstance(event, RealtimeInputSpeechEndEvent):
        said = {"type": "turn_end"}  # its answer is owed
    elif isinstance(event, FunctionToolCallEvent):
        if event.part.tool_name != realtime_calls.END_CALL:
            step: list[dict[str, Any]] = []
            record_tool_call(step, event)
            said = working(trace_label(step[0]))
    elif isinstance(event, FunctionToolResultEvent):
        part = event.part
        if (
            part.tool_name == realtime_calls.END_CALL
            and isinstance(part, ToolReturnPart)
            and part.outcome == "success"
        ):
            said = {"type": "hang_up"}  # after the goodbye has played
    elif isinstance(event, RealtimeTurnCompleteEvent):
        said = working(None)
    elif (
        isinstance(event, PartStartEvent)
        and isinstance(event.part, SpeechPart)
        and event.part.speaker == "user"
    ):
        # Gemini reports no onset of speech: your first transcribed words
        # are it, and "heard" is the end. No quiet counts in between.
        said = {"type": "hearing"}
    elif hers and hers.transcript:
        # Her words so far, as she says them: a card on screen follows
        # the part she names (mentions.js).
        said = {"type": "saying", "text": hers.transcript}
    elif isinstance(event, PartEndEvent) and isinstance(event.part, SpeechPart):
        side = "heard" if event.part.speaker == "user" else "said"
        said = {"type": side, "text": event.part.transcript or ""}
    if said:
        await send(ws, said)


@contextlib.contextmanager
def staging(ws: WebSocket) -> Iterator[None]:
    """Each stage of a local call (``call_stages``: hearing, the model
    reading the call) to the page as a step, its status line and trail;
    None ends a turn's steps with no answer to come. Her voice stopping
    (``call_notices``) is a notice on the page; the call goes on."""

    def told(stage: str | None) -> None:
        background(send(ws, working(stage)))

    def noticed(text: str) -> None:
        background(send(ws, {"type": "notice", "text": text}))

    with call_stages.watching(told), call_notices.watching(noticed):
        yield
