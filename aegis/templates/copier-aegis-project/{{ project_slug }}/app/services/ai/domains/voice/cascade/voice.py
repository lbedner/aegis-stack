"""Her voice on a chain call: each sentence said as it is written, and
how much of what she has said is still to be heard.

Written is not said: whoever plays the call queues each piece behind the
last, and a fast model has written a whole answer while its first
sentence still plays (Splash, 2026-12-06). Told to stop then, she talked
on to the end of it; an approval made then was answered under it.
"""

import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Any

from pydantic_ai.realtime.codec import AudioDelta, OutputTranscript

from ..tts import realtime

# What the call says out (Kokoro's).
OUTPUT_RATE = realtime.RATE

# A sentence into PCM16 at ``OUTPUT_RATE``.
Say = Callable[[str], Awaitable[bytes]]


class Voice:
    """What one call says: ``say`` makes each sentence's audio, ``tell``
    hands the call what was said."""

    def __init__(self, say: Say, tell: Callable[[Any], None]) -> None:
        self._say, self._tell = say, tell
        self.spoke = False  # the answer in flight has said something
        # ponytail: when it has all played is reckoned here, as the page
        # queues it (voice.js ``playhead``); have the player report it if
        # the two ever drift by more than the network between them.
        self._until = 0.0

    async def say(self, sentence: str, said: list[str]) -> None:
        """``sentence`` said, after those ``said`` before it."""
        text = sentence.strip()
        self.spoke = True
        audio = await self._say(text)
        seconds = len(audio) / 2 / OUTPUT_RATE  # PCM16
        self._until = max(time.monotonic(), self._until) + seconds
        self._tell(AudioDelta(audio))
        self._tell(OutputTranscript((" " if said else "") + text))
        said.append(text)

    def left(self) -> float:
        """Seconds of what she has said still to be heard."""
        return max(0.0, self._until - time.monotonic())

    def drop(self) -> None:
        """Spoken over: what is not yet heard never will be."""
        self._until = 0.0

    async def heard(self) -> None:
        """Returns once all she has said has played."""
        while left := self.left():
            await asyncio.sleep(left)
