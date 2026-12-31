"""A voice spoken to in text: one live call (``realtime_calls``) put a
question at a time as a text turn, her answer heard as it is made (each
piece of its audio handed to ``play``) and its words given back once said.

A provider that ends the call (Gemini Live closes one idle for two
minutes) does not end her: the next question opens a new call into the
same conversation, told the meeting afresh (``told``).

It is her, built the way a live call builds her (``open_call``: her
prompt, tools and code mode on the live engine), and driven the way one
is (``drive``): her tools run in a turn's context, each turn is saved into
the conversation, the call's usage is priced. The meeting bot answers a
question put to her in a call this way, so she is heard as she thinks, not
once a reply and its speech are both made.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
import contextvars
from typing import TYPE_CHECKING, Any

from app.core.config import settings
from app.core.log import logger
from app.services.ai.domains.voice import live_engines
from app.services.ai.domains.voice.realtime_calls import (
    FAST_EXPIRE_SECONDS,
    MAX_FAST_REOPENS,
    drive,
    open_call,
)

if TYPE_CHECKING:
    from sqlmodel.ext.asyncio.session import AsyncSession

# Where a piece of her voice goes, at its sample rate (PCM16, mono): back
# once it is about to be heard (paced to what plays), since ``stop`` cuts
# her answer where ``play`` has taken it to.
Play = Callable[[bytes, int], Awaitable[None]]
# The longest one answer may take, tools and all, before it is given up.
ANSWER_SECONDS = 90.0
# How long the call may take to come up before she is not live after all.
OPEN_SECONDS = 15.0


class LiveVoice:
    """Her, live: ``ask`` puts a question to her and gives back what she
    said, one question at a time; her voice goes to ``play`` as it comes,
    and ``on_end`` hears when a call is over, however it ends. A call
    over, ``dial`` opens the next one (whether it came up)."""

    def __init__(
        self,
        play: Play,
        on_end: Callable[[], Awaitable[None]] | None = None,
        dial: Callable[[], Awaitable[bool]] | None = None,
    ) -> None:
        self.play, self.on_end, self.dial = play, on_end, dial
        self.ready = asyncio.Event()  # the call is up
        self.told: set[str] = set()  # the meeting's lines this call has heard
        self._session: Any = None
        self._reply: asyncio.Future[str] | None = None
        self._one = asyncio.Lock()
        self._dialing = asyncio.Lock()  # one call opened again, not one each
        self._said: list[str] = []

    @property
    def open(self) -> bool:
        """Whether she can be asked: her call is up, or can be opened again."""
        return self._session is not None or self.dial is not None

    async def up(self) -> None:
        """Her call up, opened again where the last one ended (``told``
        emptied); RuntimeError where it cannot be, and she is over."""
        async with self._dialing:
            if self._session is not None:
                return
            if self.dial is None or not await self.dial():
                self.dial = None
                raise RuntimeError("Her live call is over")

    async def ask(self, text: str) -> str:
        """Her answer to ``text``: heard as she makes it, its words once she
        has said it all. RuntimeError once the call is over; TimeoutError
        past ``ANSWER_SECONDS``, the call then ended so the answer given up
        on neither plays on nor lands on the next question."""
        async with self._one:
            await self.up()
            self._reply = asyncio.get_running_loop().create_future()
            await self._session.send(text)
            try:
                async with asyncio.timeout(ANSWER_SECONDS):
                    said = await self._reply
            except TimeoutError:
                await self.close()
                raise
            self._said.append(said)
            return said

    def spoke(self, text: str) -> bool:
        """Whether ``text`` is an answer she said aloud here."""
        return text in self._said

    async def stop(self) -> None:
        """Told to stop: the answer she is saying cancelled where it was
        heard to (its audio not yet played discarded), and the question it
        answers given nothing; the call stays up for the next."""
        await self.turned(("", "", []))
        if (session := self._session) is not None:
            await session.interrupt(played_bytes=session.played_audio_bytes)

    async def turned(self, turn: tuple[str, str, list[dict[str, Any]]]) -> None:
        """Each finished turn of the call (``drive``'s ``on_turn``): what she
        said is the answer owed."""
        if self._reply is not None and not self._reply.done():
            self._reply.set_result(turn[1])

    async def carry(self, session: Any) -> None:
        """Beside the call (``drive``'s ``alongside``): her voice to
        ``play`` as it comes, until the call is over. One that came up
        after ``close(for_good=True)`` is hung up: no one is left to."""
        if self.dial is None:
            await session.close()
            return
        self._session = session
        self.told = set()  # a new call has heard none of the meeting
        self.ready.set()
        rate = session.audio_output_sample_rate
        try:
            async for chunk in session.stream_audio():
                await self.play(chunk, rate)
        finally:
            if self._session in (session, None):  # not a newer call's
                self._session = None
                if self._reply is not None and not self._reply.done():
                    self._reply.set_exception(RuntimeError("Her live call ended"))
                if self.on_end is not None:
                    await self.on_end()

    async def close(self, *, for_good: bool = False) -> None:
        """The call ended, where it is still up; ``for_good``, none opened
        again."""
        if for_good:
            self.dial = None
        session, self._session = self._session, None
        if session is not None:
            await session.close()


@asynccontextmanager
async def live_voice(
    ai: Any,
    *,
    ledger: AsyncSession,
    engine: Any,
    play: Play,
    surface: str,
    user_id: str = "default",
    owner_user_id: int | None = None,
    voice: Any = None,
    agent_slug: str | None = None,
    on_end: Callable[[], Awaitable[None]] | None = None,
    instructions: str | None = None,
) -> AsyncGenerator[LiveVoice | None]:
    """Her live voice (``LiveVoice``) on ``engine`` (``live_engines.resolve``,
    in the caller's session), saved into a conversation of ``surface``'s,
    as ``user_id`` and owned by ``owner_user_id``, sounding as ``voice``
    (settings in a voice; else the active one, ``profiles.active_settings``),
    talking as the engine's call
    manners say or the caller's (``instructions``: a meeting's); None where
    the call would not come up, for the caller to answer the way it did,
    and on GPT-Live, which listens and talks at once: asked a question as
    text, it says nothing until its session expires. She cannot hang it up
    (asked one question after another, a "thanks" must not end it). The
    call's cost is kept on ``ledger`` (``drive``)."""
    if live_engines.is_gpt_live(live_engines.realtime_model(engine)):
        yield None
        return
    from app.services.ai.domains.voice import profiles

    # Only the webserver applies the active voice at startup (a worker or a
    # bot reads it here).
    voice = voice or await profiles.active_settings(ledger, settings)

    def build(conversation: Any = None) -> Awaitable[tuple[Any, Any, str]]:
        return open_call(
            ai,
            engine,
            user_id=user_id,
            owner_user_id=owner_user_id,
            surface=surface,
            agent_slug=agent_slug,
            voice=voice,
            conversation=conversation,
            hang_up=False,
            instructions=instructions,
        )

    try:
        conversation, realtime, answers = await build()
    except Exception:
        logger.exception("Her live voice could not be made; she answers as before")
        yield None
        return
    calls: list[asyncio.Task[str]] = []
    # Every call's, not that of the question that opens one again.
    opened_in = contextvars.copy_context()
    fast_expires = 0

    async def dial(realtime: Any = None) -> bool:
        """A call up into the conversation (built afresh, but for the
        first), or over (refused as it opened): whichever comes first."""
        if realtime is None:
            try:
                # Read again: what the last call said is in it.
                now = await ai.get_conversation(conversation.id)
                _, realtime, _ = await build(now or conversation)
            except Exception:
                logger.exception("Her live call could not be opened again")
                return False
            if spoken.dial is None:  # closed for good while building
                return False
        spoken.ready.clear()
        carried: asyncio.Task[None] | None = None
        started = asyncio.get_running_loop().time()

        async def carry(session: Any) -> None:
            nonlocal carried
            carried = asyncio.current_task()
            await spoken.carry(session)

        async def run() -> str:
            nonlocal fast_expires
            how = await drive(
                ai,
                realtime,
                ledger=ledger,
                conversation_id=conversation.id,
                model=live_engines.realtime_model(engine),
                agent_slug=answers,
                user_id=user_id,
                owner_user_id=owner_user_id,
                alongside=carry,
                on_turn=spoken.turned,
            )
            if how == "expired" and spoken.dial is not None:
                if asyncio.get_running_loop().time() - started < FAST_EXPIRE_SECONDS:
                    fast_expires += 1
                else:
                    fast_expires = 0
                if fast_expires > MAX_FAST_REOPENS:
                    logger.warning("Her live call kept expiring; she answers as before")
                    spoken.dial = None
                else:
                    if carried is not None:
                        await asyncio.gather(carried, return_exceptions=True)
                    if spoken.dial is None:  # closed for good while cleaning up
                        return how
                    with suppress(RuntimeError):  # dial() already logs why
                        await spoken.up()
            return how

        call = asyncio.create_task(run(), context=opened_in.copy())
        calls.append(call)
        up = asyncio.create_task(spoken.ready.wait())
        await asyncio.wait(
            {call, up}, timeout=OPEN_SECONDS, return_when="FIRST_COMPLETED"
        )
        if spoken.ready.is_set():
            return True
        logger.warning("Her live call did not come up; she answers as before")
        up.cancel()
        call.cancel()
        with suppress(asyncio.CancelledError):  # the cancel just asked for
            await call
        return False

    spoken = LiveVoice(play, on_end, dial)
    if not await dial(realtime):
        yield None
        return
    try:
        yield spoken
    finally:
        await spoken.close(for_good=True)
        while calls:
            batch, calls[:] = calls[:], []
            await asyncio.gather(*batch, return_exceptions=True)
