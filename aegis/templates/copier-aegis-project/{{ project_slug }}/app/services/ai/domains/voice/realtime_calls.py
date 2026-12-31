"""A live call: one path for every engine.

The realtime model IS the brain: the voice agent's prompt, tools and code
mode, built exactly as a turn builds it. The app's server holds the
provider session (the key never leaves it) and the page carries the audio
over the app's own WebSocket (``routes/partials/chat_live.py``). ``drive``
runs the agent's tools in a turn's context, saves each finished turn into
the conversation (what was heard, what was said, the steps - so the thread
shows it like a typed turn), and bills the call's ledger row as it runs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from pydantic_ai.messages import ModelMessage, ModelRequest, RealtimeSessionErrorEvent
from pydantic_ai.toolsets import FunctionToolset
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.chat_transcript import DRAW_CARD
from app.core.log import logger
from app.services.ai.domains.chat.cards import card_stage
from app.services.ai.domains.chat.chat_kit import ChatMessage, to_model_history
from app.services.ai.domains.chat.chat_kit.models import ChatRole
from app.services.ai.domains.chat.readings import reading_stage
from app.services.ai.domains.chat.user_memory import memory_user
from app.services.ai.domains.spend import calls
from app.services.ai.domains.voice import delivery, gpt_live, live_engines
from app.services.ai.domains.voice.call_turns import (
    END_CALL as END_CALL,  # what the call path reads it as
)
from app.services.ai.domains.voice.call_turns import TurnLog, end_call, save_turn
from app.services.ai.domains.voice.cascade import call as cascade
from app.services.ai.domains.voice.cascade.unsaid import Check
from app.services.ai.domains.voice.live_engines import is_gpt_live
from app.services.ai.domains.voice.session_settings import session_settings
from app.services.ai.domains.voice.spoken import pronunciation_instructions
from app.services.ai.models import AIProvider, MessageRole
from app.services.ai.models.answer_length import DEFAULT_CALL_LENGTH
from app.services.ai.service.prompt import today_line

# How long a dropped call stays one to pick up: a call within this of the
# cut resumes it; after, it is a new call. The conversation is the memory;
# this is only its age.
RESUME_WINDOW = timedelta(minutes=15)
# Who ended a call: the person (the page hung up), the provider (it closed
# the session, the page still on), the provider's session time limit (open
# a new session on the same conversation), or an error.
CallEnd = Literal["page", "provider", "expired", "error"]
# Provider error codes saying the session hit its time limit (OpenAI Realtime
# sends ``session_expired`` at 60 minutes; GPT-Live sends ``live_session_expired``).
SESSION_EXPIRED_CODES = frozenset({"session_expired", "live_session_expired"})
# Bounds reopening when a provider expires sessions back to back.
FAST_EXPIRE_SECONDS = 60.0
MAX_FAST_REOPENS = 3
# How long a call whose events stopped waits for the page to have hung up
# before it reads as the provider's end.
HANG_UP_GRACE = 0.5


def _elapsed(started: datetime) -> float:
    """A call's length so far, in seconds: what a model priced by time bills."""
    return (datetime.now(UTC) - started).total_seconds()


# A call ends on the agent's tool (``call_turns.end_call``), not on a
# phrase the page listens for: a model can drop a phrase. The page hangs up
# when it sees the call.
CALL_TOOLS = FunctionToolset([end_call])


def resumed(conversation: Any, now: datetime | None = None) -> str | None:
    """What was asked when the last call dropped, if it dropped within
    ``RESUME_WINDOW`` mid-answer; else None."""
    if not conversation.messages:
        return None
    last = conversation.messages[-1]
    meta = last.metadata or {}
    if last.role != MessageRole.ASSISTANT or not meta.get("interrupted"):
        return None
    at = last.timestamp if last.timestamp.tzinfo else last.timestamp.replace(tzinfo=UTC)
    if (now or datetime.now(UTC)) - at > RESUME_WINDOW:
        return None
    return meta.get("asked") or None


# What GPT-Live takes as past turns: OpenAI refuses a seed
# (``session.input``) of more than 128 items or 8,192 tokens, measured
# 2026-11-22; tokens at 3 characters, which errs short.
LIVE_SEED_ITEMS = 128
LIVE_SEED_CHARS = 8_192 * 3


def _seed_size(conversation: Any) -> int:
    """How many of the thread's latest turns GPT-Live is seeded with."""
    from app.services.ai.service.prompt import replayed, steps_ahead

    room, size = LIVE_SEED_CHARS, 0
    for message in reversed(replayed(conversation.messages)[-LIVE_SEED_ITEMS:]):
        room -= len(steps_ahead(message)) + len(message.content)
        if room < 0:
            break
        size += 1
    return size


def _seeded(setup: Any, size: int) -> list[ModelMessage]:
    """The thread's latest ``size`` turns, as far back as her prompt's
    window reaches (``setup.history_start``), as the turns they were: a
    reply with what its turn did. GPT-Live's voice hears them, and its
    backend reads them (15,650 tokens seeded, 1,733 not, 2026-11-22)."""
    from app.services.ai.service.prompt import replayed, steps_ahead

    turns = replayed(setup.conversation.messages)
    tail = turns[max(setup.history_start, len(turns) - size) :]
    return to_model_history(
        [
            ChatMessage(
                role=cast(ChatRole, m.role.value), content=steps_ahead(m) + m.content
            )
            for m in tail
        ]
    )


async def realtime_for(
    ai: Any,
    *,
    conversation: Any,
    model: str,
    agent_slug: str | None,
    voice: Any,
    user_id: str,
    owner_user_id: int | None = None,
    subject: str | None = None,
    admin: bool | None = None,
    instructions: str | None = None,
    voice_instructions: str | None = None,
    max_output_tokens: int | None = None,
    hang_up: bool = True,
    chained: bool = False,
    steering: list[str] | None = None,
) -> tuple[Any, str]:
    """The agent on ``model`` (a Pydantic AI realtime model string, or a chat
    model's a ``chained`` call thinks with), built for the caller (``user_id``,
    ``owner_user_id``, ``admin``) about the call's ``subject`` by the function
    a typed turn builds her with (``_build_turn``), and the slug of the agent
    she is (``held_agent``: ``agent_slug``, else the one the conversation is
    held with), for ``drive`` to bind, at its call length; ``instructions``
    close its prompt, ``max_output_tokens`` caps a reply. Without ``hang_up``
    she has no ``end_call``: the caller ends it. Her delivery (``voice``),
    fitted to what it steers (``steering``), and her pronunciations go to the
    model that speaks (a chain's TTS fits its own); how she words things, to
    the one that writes."""
    from app.services.ai.service.chat import held_agent

    live = is_gpt_live(model)
    style = None if chained else delivery.spoken_by(voice, steering or [])
    wording = delivery.wording(voice)
    instructions = "\n\n".join(filter(None, (instructions, wording))) or None
    manners = (instructions, style, pronunciation_instructions(), voice_instructions)
    spoken = "\n\n".join(filter(None, manners))
    # A call answers as its agent without taking the thread: typed turns
    # after it would answer as the voice model.
    config = await held_agent(conversation, agent_slug, hand_over=False)
    slug = config.slug
    # GPT-Live's voice takes the call manners as its own (``session_settings``),
    # at the call length; its backend, which writes what the voice says,
    # takes the call's section. Told nothing, it answered as typed, and the
    # voice read that out (2026-11-30).
    config = config.on_a_call().led_by(instructions if live else spoken)
    if live:
        spoken = f"{spoken}\n\n{config.answer_section}"
    seeded = _seed_size(conversation) if live else 0
    setup = await ai._build_turn(
        conversation,
        config,
        user_id=user_id,
        subject=subject,
        owner_user_id=owner_user_id,
        admin=admin,
        seeded=seeded,
    )
    agent, history = setup.agent, setup.conversation_context
    past = None
    if live:
        # Its voice hears the thread as every other engine does: told only
        # the manners, it made answers up (2026-11-16). The summary rides in
        # its instructions; the latest turns as past turns (``_seeded``).
        past = _seeded(setup, seeded)
        if past:
            # Past turns are taken to open with her prompt: without it here,
            # a call into a thread would be sent none.
            past = [ModelRequest(parts=await agent.system_prompt_parts()), *past]
        spoken = "\n\n".join(filter(None, (spoken, setup.history_summary)))
    realtime = agent.realtime(
        await cascade.for_call(
            ai,
            model,
            user_id=user_id,
            check=Check(
                brief=config.call_length == DEFAULT_CALL_LENGTH,
                draws=DRAW_CARD in config.tool_names,
            ),
        )
        if chained
        else gpt_live.for_call(model),
        # Her prompt is the agent's own, which opens the session. A typed
        # question carries the date; a call has none beside it, and "last
        # month" was read as this one (2026-12-23).
        instructions="\n\n".join(filter(None, (history, today_line()))),
        model_settings=session_settings(
            model,
            voice,
            max_output_tokens,
            spoken,
            chained,
            steering,
            config.temperature,
        ),
        toolsets=[CALL_TOOLS] if hang_up else [],
        # GPT-Live's voice: its thread as past turns (``_seeded``). Every
        # other engine reads it in its prompt.
        message_history=past,
    )
    return realtime, slug


async def open_call(
    ai: Any,
    engine: Any,
    *,
    user_id: str,
    surface: str,
    agent_slug: str | None,
    voice: Any,
    conversation: Any = None,
    owner_user_id: int | None = None,
    subject: str | None = None,
    admin: bool | None = None,
    hang_up: bool = True,
    instructions: str | None = None,
) -> tuple[Any, Any, str]:
    """A live call on ``engine`` (``live_engines``): the conversation it
    saves into (``conversation``, else a new one of ``surface``'s for
    ``user_id`` about ``subject``), her, built for it on the engine's
    model with its call manners (``realtime_for``), or the caller's
    (``instructions``: a call with others in it, such as a meeting), in
    ``voice`` (settings sounding as the active voice), and the agent she
    is, for ``drive``."""
    model = live_engines.realtime_model(engine)
    if conversation is None:
        conversation = await ai.conversation_manager.create_conversation(
            provider=AIProvider(engine.llm.served_by.slug),
            model=model,
            user_id=user_id,
            surface=surface,
            subject=subject,
        )
    realtime, slug = await realtime_for(
        ai,
        conversation=conversation,
        model=model,
        agent_slug=agent_slug,
        voice=voice,
        user_id=user_id,
        owner_user_id=owner_user_id,
        subject=subject,
        admin=admin,
        instructions=engine.instructions if instructions is None else instructions,
        voice_instructions=engine.voice_instructions,
        max_output_tokens=live_engines.reply_cap(engine),
        hang_up=hang_up,
        chained=live_engines.chained(engine),
        steering=engine.steers,
    )
    return conversation, realtime, slug


async def cut_where_heard(session: Any, played: Any) -> bool:
    """Talked over on a call: her turn cut where the page had played her
    voice to (``played`` bytes of it), on an engine that takes cutting
    (GPT-Live does not); True when cut. Only the page knows: her voice
    reaches it faster than it plays, so the session counts all of it heard
    (``handle_barge_in`` is for a device that plays as it pulls)."""
    if not session.profile.get("supports_interruption"):
        return False
    if type(played) is not int or played < 0:
        return False
    return bool(await session.interrupt(played_bytes=played))


async def drive(
    ai: Any,
    realtime: Any,
    *,
    ledger: AsyncSession,
    conversation_id: str,
    model: str,
    agent_slug: str | None,
    user_id: str,
    owner_user_id: int | None = None,
    subject: str | None = None,
    admin: bool | None = None,
    alongside: Callable[[Any], Awaitable[None]] | None = None,
    on_event: Callable[[Any], Awaitable[None]] | None = None,
    on_saved: Callable[[float], Awaitable[None]] | None = None,
    on_drawn: Callable[[list[str]], Awaitable[None]] | None = None,
    on_turn: Callable[[tuple[str, str, list[dict[str, Any]]]], Awaitable[None]]
    | None = None,
) -> CallEnd:
    """Run one call to its end, and say who ended it (``CallEnd``): the
    agent's tools in a turn's context, each finished turn saved into the
    conversation, the call's ledger row billed as each is (``call_cost``).
    ``alongside`` runs beside the events for the length of the call (the
    audio both ways), ``on_event`` sees every event, ``on_saved`` hears of
    each saved turn with the call's own cost so far, and ``on_drawn`` of the
    cards a step drew as it finishes - so a chart is up while it is being
    talked about, not once the turn is saved. ``on_turn`` has each finished
    turn (what was heard, what was said, its steps) before it is saved.
    The call's row is written on ``ledger``, each write committed."""
    started = datetime.now(UTC)
    usage = None
    ended: CallEnd = "provider"
    expired = reading = False
    beside: asyncio.Task[None] | None = None
    log = TurnLog()
    provider, bare = live_engines.split_model(model)
    # The call so far, at the last saved turn: each turn keeps its share.
    so_far = {"input_tokens": 0, "output_tokens": 0, "cost": 0.0}
    rates = await calls.realtime_price(bare)
    # The rates of the model it hands its work to, read once it has; only
    # a model priced by time hands its work elsewhere (GPT-Live).
    delegated: calls.llm_queries.Rates | None = None
    looked = not calls.per_second(rates)

    async def handed_to(session: Any) -> None:
        nonlocal delegated, looked
        if not looked and (name := calls.delegated_to(session)):
            looked = True
            delegated = await calls.realtime_price(name)

    # The call's ledger row, written beside the audio rather than ahead of
    # it; each bill waits for it (``row``), and so does the call's end.
    opening: asyncio.Task[int | None] | None = None

    async def row() -> int | None:
        """The call's ledger row once written; None when it was not."""
        return await opening if opening is not None else None

    async def keep(
        session: Any, turn: tuple[str, str, list[dict[str, Any]]], interrupted: bool
    ) -> float:
        """Save one turn with its share of the call, billing the call's row;
        the call's cost so far."""
        nonlocal so_far
        row_id, _ = await row(), await handed_to(session)  # row first: no write met
        now = {
            "input_tokens": session.usage.input_tokens or 0,
            "output_tokens": session.usage.output_tokens or 0,
            "cost": await calls.bill_realtime(
                ledger,
                row_id,
                session.usage,
                seconds=_elapsed(started),
                rates=rates,
                delegated=delegated,
            ),
        }
        shares: dict[str, Any] = {k: now[k] - so_far[k] for k in now}
        for timed in ("first_word_ms", "response_time_ms"):
            if (ms := getattr(log, timed)) is not None:
                shares[timed] = ms
                setattr(log, timed, None)
        await save_turn(
            ai,
            conversation_id,
            *turn,
            model=bare,
            provider=provider or "openai",
            usage=shares,
            interrupted=interrupted,
            agent=agent_slug,
        )
        so_far = now
        return float(now["cost"])

    try:
        with (
            memory_user(
                user_id,
                owner_user_id=owner_user_id,
                agent_slug=agent_slug,
                conversation_id=conversation_id,
                subject=subject,
                admin=admin,
            ),
            reading_stage(),
            # Heard beside a card only where the call shows them (the
            # page's; a meeting's room is shown none).
            card_stage(heard=on_drawn is not None) as drawn,
        ):
            log.drawn = drawn
            async with realtime.session() as session:
                opening = asyncio.create_task(
                    calls.open_realtime(
                        ledger, bare, conversation_id=conversation_id, user_id=user_id
                    )
                )
                # A turn the call hands off (a picture looked at) names
                # this row, so the call's thinking is read from its turns.
                handing = calls.handing_off.set(opening)
                beside = asyncio.create_task(alongside(session)) if alongside else None
                try:
                    events = session.__aiter__()
                    while True:
                        reading = True
                        try:
                            event = await anext(events)
                        except StopAsyncIteration:
                            break
                        reading = False
                        if on_event:
                            await on_event(event)
                        if isinstance(event, RealtimeSessionErrorEvent):
                            if event.code in SESSION_EXPIRED_CODES:
                                expired = True
                                logger.info(
                                    "A live call reached its time limit",
                                    error=event.message,
                                    code=event.code,
                                    model=model,
                                )
                            else:
                                # Work the session lost (GPT-Live's backend
                                # failing or stopping short): the call carries
                                # on, but it went quiet with no word of why
                                # (2026-11-22).
                                logger.warning(
                                    "A live call lost work",
                                    error=event.message,
                                    code=event.code,
                                    model=model,
                                )
                        if log.observe(event) and (turn := log.take()):
                            if on_turn:
                                await on_turn(turn)
                            cost = await keep(session, turn, interrupted=False)
                            if on_saved:
                                await on_saved(cost)
                        if log.shown and on_drawn:
                            await on_drawn(log.shown)
                    if beside is not None:
                        done, _ = await asyncio.wait({beside}, timeout=HANG_UP_GRACE)
                        if done:
                            ended = "page"
                    reading = False
                    if expired and ended != "page":
                        ended = "expired"
                finally:
                    # A dropped call still used what it used, and still
                    # said and ran what it did: the turn it cut is kept.
                    usage = session.usage
                    await handed_to(session)
                    if cut := log.take():
                        try:
                            await keep(session, cut, interrupted=True)
                        except Exception:
                            logger.exception("Saving a cut-off turn failed")
                    if beside:
                        beside.cancel()
                    calls.handing_off.reset(handing)
    except Exception:
        if expired and reading and (beside is None or not beside.done()):
            ended = "expired"
            logger.info("A live call ended at its time limit", model=model)
        else:
            ended = "error"
            logger.exception("A live call ended with an error")
    finally:
        seconds, row_id = _elapsed(started), await row()  # billed or not
        if usage is not None:
            await calls.bill_realtime(
                ledger,
                row_id,
                usage,
                seconds=seconds,
                rates=rates,
                delegated=delegated,
                success=ended != "error",
            )
        logger.info(
            "Live call ended",
            ended_by=ended,
            seconds=round(seconds, 1),
            model=model,
            conversation_id=conversation_id,
        )
    return ended
