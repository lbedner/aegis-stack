"""A stand-in for a Pydantic AI realtime agent and its session (#273).

It plays given events, one burst after the call's first audio (or its
first text turn, ``after_text``; or at once), then stays open until
closed, the way a call waits on the person; or (``ends``) the provider
ends it once they are played.
Its voice is one chunk of audio (once given its opening, or once it hears
you too: ``speaks_after_audio``), also its first event where ``voiced``. What it was sent is kept for
the test.
An event that is a coroutine function is awaited where it falls instead
(a tool the agent runs mid-call).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from pydantic_ai.messages import PartDeltaEvent, SpeechPartDelta, SystemPromptPart

from app.services.ai.domains.voice.live_engines import GEMINI_LIVE

VOICE = b"\x00\x01\x02\x03"
# A live engine as ``live_engines.resolve`` gives it.
ENGINE = SimpleNamespace(
    key="gemini-live",
    instructions="## THIS IS A LIVE VOICE CALL",
    voice_instructions=None,
    steers=GEMINI_LIVE,
    max_output_tokens=1_200,
    llm=SimpleNamespace(
        model_id="gemini-3.8-live",
        title="Gemini 3.8 Live",
        mode="realtime",
        served_by=SimpleNamespace(slug="google"),
    ),
)


async def until(check: Callable[[], bool]) -> None:
    """Wait for ``check``, a few seconds at most: a test fails, never hangs."""
    async with asyncio.timeout(5):
        while not check():
            await asyncio.sleep(0.01)


class FakeSession:
    audio_input_sample_rate = 16_000
    audio_output_sample_rate = 24_000
    speaks_after_audio = False  # its voice waits for the caller's first audio
    voiced = False  # its voice comes as its first event too, as a call's page reads it
    profile: dict[str, Any] = {}  # what the model is (``RealtimeModelProfile``)

    def __init__(
        self,
        events: list[Any],
        *,
        after_audio: bool,
        ends: bool,
        after_text: bool,
    ) -> None:
        self.events = events
        self.after_audio = after_audio
        self.after_text = after_text
        self.ends = ends
        self.audio: list[bytes] = []
        self.sent: list[str] = []
        self.app_lines: list[str] = []  # the app's own lines (``SystemPromptPart``)
        self.interrupted: list[int] = []  # where each answer was cut off
        self.played_audio_bytes = 0
        self.usage = SimpleNamespace(input_tokens=100, output_tokens=40)
        self.messages: list[Any] = []  # the session's, as Pydantic AI keeps them
        self._heard: asyncio.Event | None = None
        self._asked: asyncio.Event | None = None
        self._closed: asyncio.Event | None = None

    def _flag(self, name: str) -> asyncio.Event:
        # Made on first use, inside the loop that serves the call.
        if getattr(self, name) is None:
            setattr(self, name, asyncio.Event())
        flag: asyncio.Event = getattr(self, name)
        return flag

    def all_messages(self) -> list[Any]:
        return self.messages

    async def _until(self, name: str) -> bool:
        """Until this flag is set or the call is closed; whether it closed."""
        waits = [
            asyncio.ensure_future(self._flag(flag).wait()) for flag in (name, "_closed")
        ]
        _, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        for wait in pending:
            wait.cancel()
        return self._flag("_closed").is_set()

    async def send_audio(self, data: bytes) -> None:
        self.audio.append(data)
        self._flag("_heard").set()

    async def send(self, content: Any) -> None:
        if isinstance(content, SystemPromptPart):
            self.app_lines.append(content.content)
        else:
            self.sent.append(content)
        self._flag("_asked").set()

    async def close(self) -> None:
        self._flag("_closed").set()

    async def interrupt(self, *, played_bytes: int) -> bool:
        self.interrupted.append(played_bytes)
        return True

    async def _voice(self) -> bool:
        """Until she speaks: once given her opening (the page ready), or
        once she hears you too (``speaks_after_audio``); whether it closed."""
        if await self._until("_asked"):
            return True
        return self.speaks_after_audio and await self._until("_heard")

    def stream_audio(self) -> AsyncIterator[bytes]:
        async def voice() -> AsyncIterator[bytes]:
            if await self._voice():
                return
            yield VOICE
            await self._flag("_closed").wait()

        return voice()

    def __aiter__(self) -> AsyncIterator[Any]:
        async def events() -> AsyncIterator[Any]:
            if self.voiced:  # its voice as its events carry it, first
                if await self._voice():
                    return
                voice = SpeechPartDelta(speaker="assistant", audio_chunk=VOICE)
                yield PartDeltaEvent(index=0, delta=voice)
            # A call closed before its cue ends, as a real one does.
            if self.after_audio and await self._until("_heard"):
                return
            if self.after_text and await self._until("_asked"):
                return
            for event in self.events:
                if callable(event):  # a step run mid-call, as a tool is
                    await event()
                    continue
                yield event
            if not self.ends:
                await self._flag("_closed").wait()

        return events()


class FakeRealtime:
    def __init__(
        self,
        events: list[Any],
        *,
        after_audio: bool = False,
        ends: bool = False,
        after_text: bool = False,
    ) -> None:
        self.live = FakeSession(
            events, after_audio=after_audio, ends=ends, after_text=after_text
        )
        self.provider_session: Any = "unset"

    @asynccontextmanager
    async def session(
        self, provider_session: Any = None
    ) -> AsyncGenerator[FakeSession]:
        self.provider_session = provider_session
        yield self.live


class BrokenRealtime:
    """A live call whose provider refuses it as it opens."""

    @asynccontextmanager
    async def session(self, provider_session: Any = None) -> AsyncGenerator[Any]:
        raise ConnectionError("the provider refused the call")
        yield  # an async generator, for the context manager
