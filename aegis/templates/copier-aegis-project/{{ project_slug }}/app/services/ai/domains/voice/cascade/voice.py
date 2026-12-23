"""Her voice on a chain call: each sentence of a written answer said in
turn, and how much of what she has said is still to be heard.

Written is not said: whoever plays the call queues each piece behind the
last, and a fast model has written a whole answer while its first
sentence still plays (Splash, 2026-12-06). Told to stop then, she talked
on to the end of it; an approval made then was answered under it.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import time
from typing import Any, TypeVar

from pydantic_ai.realtime.codec import AudioDelta, OutputTranscript

from app.core.hooks import Hook
from app.core.log import logger
from app.core.speech_server import SpeechServerError

from ..tts import realtime

# What the call says out (Kokoro's).
OUTPUT_RATE = realtime.RATE

# A sentence into PCM16 at ``OUTPUT_RATE``, in pieces as they are made.
Say = Callable[[str], AsyncIterator[bytes]]
# Her voice stopping on a call, to whoever watches it (the relay: a notice
# on the page), once until it speaks again: its words go on in the
# transcript, never in another voice and never ending the call.
notices = Hook("call notice")

T = TypeVar("T")


class Outage:
    """One engine of a call (its voice, its hearing) failing: the caller is
    told ``told`` once, until it works again, and the call goes on. A
    failure that says why for its caller (a ``SpeechServerError``: its
    model is still downloading) is told in its own words."""

    def __init__(self, told: str, failing: str) -> None:
        self._told, self._failing = told, failing
        self.down = False  # told, and it has not worked since

    async def guard(self, work: Awaitable[T]) -> T | None:
        """``work``'s result; None where it failed, told once an outage
        (not each sentence or turn)."""
        try:
            done = await work
        except Exception as failed:
            if not self.down:
                logger.exception(self._failing)
                said = isinstance(failed, SpeechServerError)
                notices.tell(str(failed) if said else self._told)
            self.down = True
            return None
        self.down = False
        return done


class Voice:
    """What one call says: ``say`` makes each sentence's audio, played
    as it is made, ``tell``
    hands the call what was said; ``down`` is what the caller is told when
    it cannot be said."""

    def __init__(self, say: Say, tell: Callable[[Any], None], down: str = "") -> None:
        self._say, self._tell = say, tell
        self._mute = Outage(
            down or "Her voice cannot speak", "A call's sentence could not be said"
        )
        self.spoke = False  # the answer in flight has said something
        # ponytail: when it has all played is reckoned here, as the page
        # queues it (voice.js ``playhead``); have the player report it if
        # the two ever drift by more than the network between them.
        self._until = 0.0

    async def say(self, sentence: str, said: list[str]) -> None:
        """``sentence`` said, after those ``said`` before it."""
        text = sentence.strip()
        self.spoke = True
        before = len(said)

        def worded() -> None:
            """Its words, once, ahead of its voice: the page lights a part
            she names once the voice queued ahead has played (voice.js
            ``saying``). Heard from here on, cut off or not."""
            if len(said) == before:
                self._tell(OutputTranscript((" " if said else "") + text))
                said.append(text)

        async def play() -> None:
            async for audio in self._say(text):
                worded()
                seconds = len(audio) / 2 / OUTPUT_RATE  # PCM16
                self._until = max(time.monotonic(), self._until) + seconds
                self._tell(AudioDelta(audio))

        await self._mute.guard(play())
        worded()  # her voice down, her words all the same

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
