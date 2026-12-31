"""A live call with no realtime model: the app runs the chain itself.

The caller's audio is heard (``turns``: Silero, then Smart Turn), each
finished turn transcribed (``hear``), answered by a chat model, tools and
all (``brain``), and the answer, once written whole, said a sentence at a
time (``say``); words written beside a tool call are not (``as_heard``).
Built as a Pydantic AI realtime model, so a call on it takes the one path
every engine takes (``realtime_calls``): the relay, the tools, the saved
turns and the bill are the same as on Gemini Live.

It keeps the call's history itself, as a chat model reads it: the
session's own records speech as realtime parts, and this has to answer the
moment a turn ends, before the session has read the transcript.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Coroutine
from contextlib import suppress
import time
from typing import TYPE_CHECKING, Any

from pydantic_ai.messages import (
    BinaryAudio,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    PartStartEvent,
    RealtimeInputSpeechEndEvent,
    RealtimeInputSpeechStartEvent,
    RealtimeResponseInterruptedEvent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.realtime.codec import (
    CancelResponse,
    CreateResponse,
    InputTranscript,
    RealtimeCodecEvent,
    RealtimeConnection,
    RealtimeInput,
    ResponseDone,
    SessionUsage,
    TextContext,
    ToolCall,
    ToolResult,
)
from pydantic_ai.realtime.lifecycle import InferredLifecycle

from app.core.hooks import Hook
from app.core.log import logger
from app.core.steps import THINKING
from app.services.ai.domains.chat.chat_kit.run_code_guard import in_scripts
from app.services.ai.domains.voice.call_turns import END_CALL, with_aside

from . import turns
from .voice import Outage, Voice
from .words import ENDS, filler, text_of

if TYPE_CHECKING:
    from .call import CascadeRealtimeModel

# Each stage of a turn as it starts, to whoever watches the call (the
# relay: its status line and trail), and logged with how long the one
# before took. None ends a turn's stages with no answer to come. A local
# model sat on "working" for minutes with nothing to say it was reading a
# 20k-token prompt (2026-11-21).
stages = Hook("call stage")
HEARING = "Hearing you"
WARMING = "Waiting on the model's warm-up"
READING = "The model is reading the call"


class CascadeConnection(RealtimeConnection):
    """One call: what it has heard and said, the reply in flight, and the
    tool results it waits on before answering on."""

    def __init__(
        self,
        model: CascadeRealtimeModel,
        history: list[ModelMessage],
        settings: Any,
        parameters: ModelRequestParameters,
    ) -> None:
        self._model = model
        self._history = history
        self._settings = settings
        self._parameters = parameters
        self._instructions = next(
            (
                m.instructions
                for m in reversed(history)
                if isinstance(m, ModelRequest) and m.instructions
            ),
            None,
        )
        self._ear = model._ear()
        self._check = model.check
        self._check.begin()
        self._unsaid: list[ModelMessage] = []  # answers sent back, and why
        self._aside = ""  # words dropped beside a tool call, for the next reply
        # What the call does; a failure ends it (``_failed``), None closes it.
        self._events: asyncio.Queue[RealtimeCodecEvent | Exception | None] = (
            asyncio.Queue()
        )
        # Which response, turn and input each event is about, worked out from
        # their order: nothing here names them (``InferredLifecycle``).
        self._lifecycle = InferredLifecycle()
        self._reply: asyncio.Task[None] | None = None
        self._turns: set[asyncio.Task[None]] = set()
        self._spoken = 0  # turns heard: each one's id, start to transcript
        self._waiting: dict[str, str] = {}  # tool call id -> tool name
        self._returned: list[ToolReturnPart] = []
        self._opened = False  # the first words sent are the opening cue
        self._opening: asyncio.Task[None] | None = None  # its answer
        # Words heard and not yet sent to the model (``_replied``).
        self._unasked: list[str] = []
        self._voice = Voice(model._say, self._tell, model.down)
        self._speaking = False  # the caller, between a turn's start and end
        # An answer is due: real words heard, or tool results back. It waits
        # while the caller speaks, so the next words join the question.
        self._owed = False
        self._deaf = Outage(model.deaf, "A call's words could not be heard")
        # Words not the caller's own are among the unasked (an approval
        # told beside the call, a cue): they wait for what she is saying,
        # ``_due`` the wait.
        self._told = False
        self._due: asyncio.Task[None] | None = None
        self._stage: tuple[str | None, float] = (None, time.monotonic())

    @property
    def model_name(self) -> str | None:
        return self._model.model_name

    async def send(self, content: RealtimeInput) -> Any:
        """What ``content`` asks of the call, and the lifecycle events
        sending it settled."""
        with self._lifecycle.sending(content):
            await self._take(content)
        return self._lifecycle.take_pending()

    async def _take(self, content: RealtimeInput) -> None:
        if isinstance(content, BinaryAudio):
            for heard in await asyncio.to_thread(self._ear.hear, content.data):
                await self._heard(heard)
        elif isinstance(content, str):
            if self._opened:
                self._unasked.append(content)
                self._owed = self._told = True
                self._answer()
            else:  # the opening's cue: answered, its read warming the cache
                self._opened = True
                self._asked(content)
                self._reply = self._opening = self._run(self._replied())
        elif isinstance(content, TextContext):
            self._asked(content.text)
        elif isinstance(content, ToolResult):
            self._tool_returned(content)
        elif isinstance(content, CancelResponse):
            await self._cut_off()
        elif isinstance(content, CreateResponse):
            self._owed = True
            self._answer()

    def frames(self) -> Any:
        """What the call does, a frame at a time."""
        return self._lifecycle.frames(self._said())

    async def _said(self) -> AsyncIterator[RealtimeCodecEvent]:
        while (event := await self._events.get()) is not None:
            if isinstance(event, Exception):
                raise event
            yield event

    async def close(self) -> None:
        tasks = [*self._turns, *filter(None, [self._reply])]
        for (
            task
        ) in tasks:  # all stopped before any is waited for: none starts an answer
            task.cancel()
        # A task's failure already ended the call (``_failed``).
        await asyncio.gather(*tasks, return_exceptions=True)
        self._events.put_nowait(None)

    # --- hearing ---------------------------------------------------------------

    async def _heard(self, heard: turns.Heard) -> None:
        if heard.kind == "start":
            self._speaking = True
            await self._cut_off()
            self._spoken += 1
            self._tell(RealtimeInputSpeechStartEvent(item_id=self._item))
            return
        self._speaking = False
        self._tell(RealtimeInputSpeechEndEvent(item_id=self._item))
        self._run(self._transcribed(heard.audio, self._item), kept=True)

    @property
    def _item(self) -> str:
        return f"turn-{self._spoken}"

    async def _transcribed(self, pcm: bytes, item: str) -> None:
        self._staged(HEARING)
        words = (await self._deaf.guard(self._model._hear(pcm)) or "").strip()  # told
        self._tell(InputTranscript(words, is_final=True, item_id=item))
        if words:
            self._unasked.append(words)
            self._owed = self._owed or not filler(words)
        self._answer()
        if self._reply is None or self._reply.done():
            self._staged(None)  # no answer to come
        elif self._reply is self._opening and not self._voice.spoke and self._owed:
            # Asked behind the opening's read: sent beside it, the question
            # read the whole prompt again as it ran (2026-11-21).
            self._staged(WARMING)

    def _asked(self, words: str) -> ModelRequest:
        """Words of theirs (or a cue) into the history the model reads."""
        self._aside = ""
        self._forget_unsaid()  # one cut off before it was put right
        request = self._request(UserPromptPart(words))
        self._history.append(request)
        return request

    def _sent_back(self, response: ModelResponse) -> bool:
        """Whether ``response`` goes back to her instead of being said
        (``unsaid``), its cost still told."""
        text = response.text
        fault = self._check.fault(text) if text and not response.tool_calls else None
        if fault is None:
            return False
        back: list[ModelMessage] = [response, self._request(UserPromptPart(fault))]
        self._unsaid += back
        self._history += back
        self._tell(SessionUsage(response.usage))
        return True

    def _forget_unsaid(self) -> None:
        """What was sent back leaves the history: never said, and read again
        it is an answer she gave and a caller's words that were not."""
        gone = {id(message) for message in self._unsaid}
        self._history = [m for m in self._history if id(m) not in gone]
        self._unsaid = []

    def _request(self, *parts: Any) -> ModelRequest:
        return ModelRequest(parts=list(parts), instructions=self._instructions)

    def _tool_returned(self, result: ToolResult) -> None:
        name = self._waiting.pop(result.tool_call_id, None)
        if name is None:
            return
        part = ToolReturnPart(name, result.output, tool_call_id=result.tool_call_id)
        part.outcome = "failed" if result.failed else "success"
        self._returned.append(part)
        if not self._waiting:
            self._history.append(self._request(*self._returned))
            # Her goodbye is her last word: no answer, the turn done (asked,
            # she said the call had wrapped up, 2026-12-08).
            self._owed = all(r.tool_name != END_CALL for r in self._returned)
            self._returned = []
            self._answer() if self._owed else self._tell(ResponseDone())

    # --- answering -------------------------------------------------------------

    def _answer(self) -> None:
        """An answer owed is started, unless one is in flight, its tools'
        results are not all back (``_tool_returned``) or the caller is
        still speaking (their next words join the question). Words told
        beside the call wait for what she is saying (``_told``); the
        caller's own have cut it off (``_cut_off``)."""
        if not self._owed or self._waiting or self._speaking:
            return
        if self._reply is None or self._reply.done():
            if self._told and self._voice.left():
                if self._due is None or self._due.done():
                    self._due = self._run(self._once_said(), kept=True)
                return
            self._voice.spoke = False
            self._reply = self._run(self._replied())

    async def _once_said(self) -> None:
        await self._voice.heard()
        self._answer()

    async def _cut_off(self) -> None:
        """What she is saying stops where it is (the caller spoke over it):
        the reply in flight, and what is written but not yet heard. A reply
        that has said nothing yet is dropped unheard: the caller was not
        done, and its question joins what they say next ("Um" was answered
        while they went on, 2026-11-22). The opening is not cut off before
        its first word: its read of her prompt fills the model's cache, and
        a local model took minutes over it (2026-11-21); once it speaks, the
        read is done."""
        reply = self._reply
        cut = False  # a reply stopped part said
        if reply is not None and not reply.done():
            if reply is self._opening and not self._voice.spoke:
                return
            reply.cancel()
            with suppress(asyncio.CancelledError):
                await reply
            cut = self._voice.spoke
        self._aside = ""
        if cut or self._voice.left():
            # ponytail: an answer written whole stays whole in the history
            # she reads, though part went unheard; trim it to the sentences
            # played if she starts answering as though they heard it all.
            self._voice.drop()
            if self._due is not None:
                self._due.cancel()  # asked with what they say next
            self._tell(RealtimeResponseInterruptedEvent())
        if cut:
            self._tell(ResponseDone(interrupted=True))

    async def _replied(self) -> None:
        """One answer: written whole by the brain, then said a sentence at a
        time as heard (``as_heard``); its tool calls handed to the session,
        which runs them and sends their results back."""
        self._owed = (
            False  # here, not where it is started: one stopped first owes it still
        )
        said: list[str] = []
        asked: ModelRequest | None = None
        if self._unasked:
            words = " ".join(self._unasked)
            self._unasked, self._told = [], False
            asked = self._asked(words)
        try:
            while self._sent_back(response := await self._written()):
                pass
            for sentence in filter(str.strip, ENDS.split(response.text or "")):
                await self._voice.say(sentence, said)
        except asyncio.CancelledError:
            if said:
                self._history.append(ModelResponse(parts=[TextPart(" ".join(said))]))
                self._check.begin()
            else:  # unheard: asked again, with what comes next
                if asked is not None:
                    self._history.remove(asked)
                    self._unasked.insert(0, words)
                self._owed = True
            raise
        response = in_scripts(response, self._parameters)
        self._history.append(response)
        if not response.tool_calls:
            self._forget_unsaid()  # put right, and said
            self._check.begin()
        calls = [p for p in response.parts if isinstance(p, ToolCallPart)]
        for call in calls:
            self._waiting[call.tool_call_id] = call.tool_name
            self._tell(
                ToolCall(
                    call.tool_call_id,
                    tool_name=call.tool_name,
                    args=call.args_as_json_str(),
                )
            )
        self._tell(SessionUsage(response.usage))
        self._tell(ResponseDone(finish_reason=response.finish_reason))
        self._reply = None
        self._answer()  # heard while it read

    async def _written(self) -> ModelResponse:
        """The brain's next answer, whole, its stages told on the way."""
        brain = self._model.brain
        messages = brain.prepare_messages(self._history)
        self._staged(READING)
        first = True
        async with brain.request_stream(
            messages, self._settings, self._parameters
        ) as stream:
            async for event in stream:
                if first:
                    first = False
                    # Its first token: read. A thought first is a stage.
                    thinks = isinstance(event, PartStartEvent) and isinstance(
                        event.part, ThinkingPart
                    )
                    self._staged(THINKING if thinks else None, tell=thinks)
                if text_of(event) and self._stage[0] == THINKING:
                    self._staged(None, tell=False)  # thought
            response, self._aside = with_aside(stream.get(), self._aside)
            return response

    def _staged(self, stage: str | None, *, tell: bool = True) -> None:
        """``stage`` starting (None: the last one over), to whoever watches
        (``stages``), and the one before it logged with how long it took."""
        was, began = self._stage
        if was is not None:
            logger.info(f"Call: {was} took {time.monotonic() - began:.1f}s")
        self._stage = (stage, time.monotonic())
        if tell:
            stages.tell(stage)

    def _tell(self, event: RealtimeCodecEvent) -> None:
        self._events.put_nowait(event)

    def _run(
        self, work: Coroutine[Any, Any, None], *, kept: bool = False
    ) -> asyncio.Task[None]:
        """``work`` beside the call (``kept``: cancelled with it); a failure
        ends the call with its error, where nothing read it before and the
        call sat silent (2026-11-21)."""
        task = asyncio.create_task(work)
        task.add_done_callback(self._failed)
        if kept:
            self._turns.add(task)
            task.add_done_callback(self._turns.discard)
        return task

    def _failed(self, task: asyncio.Task[None]) -> None:
        if not task.cancelled() and (error := task.exception()):
            self._events.put_nowait(error if isinstance(error, Exception) else None)
