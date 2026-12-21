"""Live engines, as table data.

A live call runs on an engine: a Pydantic AI realtime model that is the
agent's brain, reached on the one call path. Engines are rows, like agents
and voice profiles: seeded when missing, never overwritten.
The model an engine runs on - its name, its maker, its price - is the
catalog's row.
"""

from __future__ import annotations

import pytest
from sqlmodel import col, select, update
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.chat import cards
from app.services.ai.domains.voice import live_engines, realtime_calls
from app.services.ai.domains.voice.live_engines import ENGINE_SEEDS
from app.services.ai.domains.voice.profiles import SETUP
from app.services.ai.models.voice import LiveEngine
from tests._voice_catalog import seed_voice_catalog
from tests.services.ai._catalog import listed

# The first call manners an engine was seeded with: a real former default,
# which the old startup refresh would have rewritten.
FORMER = """\
## THIS IS A LIVE VOICE CALL

You are talking with them out loud, in real time. Everything below still \
applies - your role, your tools, how you work - except how you answer, which \
this section decides:

- One or two short sentences a reply. Lead with the answer.
- Never read out a list, a table or markdown. Round figures the way a person \
would say them, and say dates the way a person would.
- If there is more, say you can tell them more and let them ask.
- Before you look something up, say a few words ("Let me check") so there is \
no silence.
- When they are done - a goodbye, "that's all", thanks with nothing more to \
ask - say a short goodbye, then call end_call and say nothing more."""


@pytest.fixture
async def seeded(async_db_session: AsyncSession) -> AsyncSession:
    await seed_voice_catalog(async_db_session)
    await live_engines.seed_missing(async_db_session)
    return async_db_session


async def _keyed(session: AsyncSession) -> dict[str, LiveEngine]:
    return {row.key: row for row in await live_engines.enabled(session)}


class TestTheRows:
    @pytest.mark.asyncio
    async def test_the_engines_on_offer(self, seeded: AsyncSession) -> None:
        assert list(await _keyed(seeded)) == [
            "gemini-live",
            "gpt-realtime-2.1",
            "gpt-realtime-2.1-mini",
            "gpt-live",
        ]
        assert live_engines.DEFAULT == "gemini-live"

    @pytest.mark.asyncio
    async def test_each_says_what_its_voice_steers(self, seeded: AsyncSession) -> None:
        """An accent on every seeded engine; a locale only on Gemini Live's,
        which holds an accent only in its locale."""
        rows = await _keyed(seeded)
        assert all("accent" in row.steers for row in rows.values())
        assert [key for key, row in rows.items() if "locale" in row.steers] == [
            "gemini-live"
        ]

    @pytest.mark.asyncio
    async def test_each_names_its_model_as_pydantic_ai_does(
        self, seeded: AsyncSession
    ) -> None:
        rows = await _keyed(seeded)
        assert live_engines.realtime_model(rows["gemini-live"]) == (
            "google:gemini-3.8-live"
        )
        assert live_engines.realtime_model(rows["gpt-live"]) == "openai:gpt-live-1"

    @pytest.mark.asyncio
    async def test_an_edit_survives_the_next_seed(self, seeded: AsyncSession) -> None:
        row = (await _keyed(seeded))["gpt-realtime-2.1"]
        row.instructions = "Be terse."
        seeded.add(row)
        await seeded.commit()

        await live_engines.seed_missing(seeded)

        stored = await seeded.exec(
            select(LiveEngine.instructions).where(LiveEngine.key == row.key)
        )
        assert stored.one() == "Be terse."

    @pytest.mark.asyncio
    async def test_startup_never_rewrites_an_engines_manners(
        self, seeded: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An engine's instructions are its row's alone: startup swapped
        any it recognised as a former default for code's current text, so
        engines that held an older copy kept it while the rest moved
        (2026-12-08). Startup only adds a missing engine."""
        from app.components.backend.startup.live_engine import startup_hook
        import app.core.db as db
        from tests._session import opens

        monkeypatch.setattr(db, "get_async_session", opens(seeded))
        mine = col(LiveEngine.key) == "gemini-live"
        await seeded.exec(update(LiveEngine).where(mine).values(instructions=FORMER))
        await seeded.commit()

        await startup_hook()

        kept = await seeded.exec(select(LiveEngine.instructions).where(mine))
        assert kept.one() == FORMER

    @pytest.mark.asyncio
    async def test_only_gpt_lives_voice_is_told_when_to_hand_off(
        self, seeded: AsyncSession
    ) -> None:
        """GPT-Live's voice owns its turn-taking and hands its work off, so
        its row tells it how; every other engine's turns are its detector's
        (``session_settings``) and it does the work itself."""
        told = {
            key: row.voice_instructions for key, row in (await _keyed(seeded)).items()
        }

        assert told.pop("gpt-live") == live_engines.GPT_LIVE_MANNERS
        assert set(told.values()) == {None}


class TestHowTheyTalk:
    @pytest.mark.asyncio
    async def test_every_engine_knows_it_is_a_live_call(
        self, seeded: AsyncSession
    ) -> None:
        """The voice agent's prompt is mostly its chat prompt; spoken
        straight out, it would read lists aloud. Each engine leads with a
        live-call section, and ends the call on the tool, not a phrase."""
        for engine in (await _keyed(seeded)).values():
            assert "LIVE VOICE CALL" in (engine.instructions or "")
            assert realtime_calls.END_CALL in (engine.instructions or "")

    @pytest.mark.asyncio
    async def test_a_reply_is_capped_where_the_engine_takes_a_cap(
        self, seeded: AsyncSession
    ) -> None:
        rows = await _keyed(seeded)
        assert rows["gemini-live"].max_output_tokens
        assert rows["gpt-live"].max_output_tokens is None  # Live takes none


def test_the_active_profile_carries_its_engine() -> None:
    assert SETUP["live_engine"] == "VOICE_LIVE_ENGINE"


class TestResolving:
    def test_an_unknown_engine_is_the_default(self) -> None:
        rows = [LiveEngine(llm_id=0, key=seed["key"]) for seed in ENGINE_SEEDS]
        found = live_engines.pick(rows, "nope")
        assert found is not None and found.key == live_engines.DEFAULT

    @pytest.mark.asyncio
    async def test_a_model_the_catalog_lacks_waits_for_a_sync(
        self, async_db_session: AsyncSession
    ) -> None:
        assert await live_engines.seed_missing(async_db_session) == 0

    @pytest.mark.asyncio
    async def test_a_turned_off_engine_is_not_on_offer(
        self, async_db_session: AsyncSession
    ) -> None:
        await seed_voice_catalog(async_db_session)
        off = tuple(
            {**seed, "is_enabled": seed["key"] != "gpt-realtime-2.1"}
            for seed in ENGINE_SEEDS
        )
        await live_engines.seed_missing(async_db_session, off)

        found = await live_engines.resolve(async_db_session, "gpt-realtime-2.1")
        assert found is not None and found.key == live_engines.DEFAULT


class TestChoosing:
    @pytest.mark.asyncio
    async def test_a_model_picked_for_calls_gets_an_engine_that_talks_like_one(
        self, async_db_session: AsyncSession
    ) -> None:
        from app.services.ai.models.llm import LargeLanguageModel, LLMOrg

        await seed_voice_catalog(async_db_session)
        google = (
            await async_db_session.exec(select(LLMOrg).where(LLMOrg.slug == "google"))
        ).one()
        async_db_session.add(
            LargeLanguageModel(
                model_id="gemini-3.1-flash-live-preview",
                title="Gemini 3.1 Flash Live",
                mode="realtime",
                served_by_org_id=google.id,
            )
        )
        await async_db_session.commit()

        made = await live_engines.choose(
            async_db_session, "gemini-3.1-flash-live-preview"
        )

        assert made is not None and made.is_enabled
        assert made.instructions == live_engines.LIVE_CALL_INSTRUCTIONS
        assert made.max_output_tokens == live_engines.REPLY_CAP
        assert made.steers == live_engines.GEMINI_LIVE  # lent, to be tuned

    @pytest.mark.asyncio
    async def test_a_new_engine_talks_like_its_kinds_row_not_codes(
        self, seeded: AsyncSession
    ) -> None:
        """The manners are the rows': a model picked for calls takes its
        kind's engine's instructions as edited, code's seed only when that
        row is gone."""
        kin = (await _keyed(seeded))["gemini-live"]
        kin.instructions = "Mine."
        seeded.add(kin)
        await seeded.commit()
        await _cataloged(seeded, "qwen3.8:27b", "chat")

        made = await live_engines.choose(seeded, "qwen3.8:27b")

        assert made is not None and made.instructions == "Mine."
        assert made.steers == []  # a chain's TTS steers for it

    @pytest.mark.asyncio
    async def test_a_vendor_no_call_can_reach_is_refused(
        self, async_db_session: AsyncSession
    ) -> None:
        await listed(
            async_db_session,
            "grok-voice",
            served_by="xai",
            title="Grok Voice",
            mode="realtime",
        )

        assert await live_engines.choose(async_db_session, "grok-voice") is None

    @pytest.mark.asyncio
    async def test_a_local_chat_model_gets_an_engine_and_runs_as_a_cascade(
        self, async_db_session: AsyncSession
    ) -> None:
        """No realtime API: its call is the app's own chain (``cascade``),
        on the model string the call path builds."""
        await _cataloged(async_db_session, "qwen3.8:27b", "chat")

        made = await live_engines.choose(async_db_session, "qwen3.8:27b")

        assert made is not None and made.is_enabled
        await async_db_session.refresh(made, ["llm"])
        await async_db_session.refresh(made.llm, ["served_by"])
        assert live_engines.realtime_model(made) == "llamacpp:qwen3.8:27b"
        assert live_engines.chained(made)
        # A realtime seed's cap is sized for audio: a chain's reply is text.
        assert made.max_output_tokens is None

    @pytest.mark.asyncio
    async def test_a_cloud_chat_model_that_calls_tools_runs_as_a_chain_too(
        self, async_db_session: AsyncSession
    ) -> None:
        """Any vendor's, not a local one alone: the chain hears and speaks
        in the voice's own models and thinks with whatever chat model can
        call the agent's tools (2026-11-22)."""
        await _cataloged(
            async_db_session, "claude-sonnet-5", "chat", tools=True, org="anthropic"
        )

        made = await live_engines.choose(async_db_session, "claude-sonnet-5")

        assert made is not None
        await async_db_session.refresh(made, ["llm"])
        await async_db_session.refresh(made.llm, ["served_by"])
        assert live_engines.realtime_model(made) == "anthropic:claude-sonnet-5"
        assert live_engines.chained(made)

    @pytest.mark.asyncio
    async def test_a_chains_reply_is_capped_at_its_models_own_limit(
        self, async_db_session: AsyncSession
    ) -> None:
        """A realtime seed's 1200-token cap, sized for a minute of audio,
        left GPT-6 Luna no room to think: it said nothing (2026-11-22). A
        chain's cap is what the catalog says its model can write."""
        await _cataloged(
            async_db_session,
            "claude-sonnet-5",
            "chat",
            tools=True,
            org="anthropic",
            output=64_000,
        )
        await live_engines.choose(async_db_session, "claude-sonnet-5")

        engine = await live_engines.resolve(async_db_session, "claude-sonnet-5")

        assert engine is not None and live_engines.reply_cap(engine) == 64_000

    @pytest.mark.asyncio
    async def test_a_chain_the_catalog_says_nothing_of_is_not_capped(
        self, async_db_session: AsyncSession
    ) -> None:
        """A local model no sync has deployed yet: no limit to go by."""
        await _cataloged(async_db_session, "qwen3.8:27b", "chat")
        await live_engines.choose(async_db_session, "qwen3.8:27b")

        engine = await live_engines.resolve(async_db_session, "qwen3.8:27b")

        assert engine is not None and live_engines.reply_cap(engine) is None

    @pytest.mark.asyncio
    async def test_a_realtime_reply_keeps_its_engines_cap(
        self, seeded: AsyncSession
    ) -> None:
        engine = await live_engines.resolve(seeded, "gemini-live")

        assert engine is not None
        assert live_engines.reply_cap(engine) == engine.max_output_tokens
        assert engine.max_output_tokens

    def test_a_cloud_model_must_say_it_calls_tools(self) -> None:
        """Unknown is let through on a local engine (one that does not say);
        the cloud catalog says, so its silence is a no."""
        assert not live_engines.reachable("anthropic", "chat", "x", tools=None)
        assert live_engines.reachable("anthropic", "chat", "x", tools=True)

    @pytest.mark.asyncio
    async def test_a_local_model_that_does_not_chat_is_refused(
        self, async_db_session: AsyncSession
    ) -> None:
        await _cataloged(async_db_session, "nomic-embed", "embedding")

        assert await live_engines.choose(async_db_session, "nomic-embed") is None

    @pytest.mark.asyncio
    async def test_a_local_model_that_cannot_call_tools_is_refused(
        self, async_db_session: AsyncSession
    ) -> None:
        """A call runs on the agent's tools: a model its engine says takes
        none cannot answer one. Unknown is let through (an engine that does
        not say)."""
        await _cataloged(async_db_session, "tiny:1b", "chat", tools=False)

        assert await live_engines.choose(async_db_session, "tiny:1b") is None
        assert live_engines.reachable("llamacpp", "chat", "x", tools=None)


async def _cataloged(
    session: AsyncSession,
    model_id: str,
    mode: str,
    tools: bool | None = None,
    org: str = "llamacpp",
    output: int | None = None,
) -> None:
    """A model ``org`` serves (llama.cpp unless named), in the catalog as
    its sync leaves it: ``tools`` said on the model by a local engine, on
    its deployment by a cloud catalog; ``output`` the deployment's output
    limit (no deployment where a cloud one says neither)."""
    from app.services.ai.models.llm import LLMDeployment
    from app.services.ai.models.provider_names import LOCAL_PROVIDERS

    local = org in LOCAL_PROVIDERS
    model = await listed(
        session,
        model_id,
        served_by=org,
        mode=mode,
        supports_tools=tools if local else None,
    )
    if output is not None or (not local and tools is not None):
        session.add(
            LLMDeployment(
                llm_id=model.id,
                org_id=model.served_by_org_id,
                output_max_tokens=output or 4096,
                function_calling=bool(tools) and not local,
            )
        )
        await session.commit()


class TestTheWait:
    @pytest.mark.asyncio
    async def test_it_is_the_median_of_a_models_recent_timed_turns(
        self, async_db_session: AsyncSession
    ) -> None:
        """What the voice dialog says a caller waits for the first word:
        the middle of the model's last turns that were timed; another
        model's, and an untimed turn (Gemini says no end of speech), aside."""
        from app.models.conversation import Conversation, ConversationMessage

        talk = Conversation(title="call", user_id="7")
        async_db_session.add(talk)
        await async_db_session.flush()
        for model, waited in (
            ("qwen3.8:27b", 1200),
            ("qwen3.8:27b", 2400),
            ("qwen3.8:27b", 1800),
            ("qwen3.8:27b", None),
            ("gemini-3.8-live", 300),
        ):
            meta: dict[str, object] = {"model": model}
            if waited is not None:
                meta["first_word_ms"] = waited
            async_db_session.add(
                ConversationMessage(
                    conversation_id=talk.id, role="assistant", meta_data=meta
                )
            )
        await async_db_session.commit()

        assert await live_engines.first_word_ms(async_db_session, "qwen3.8:27b") == 1800

    @pytest.mark.asyncio
    async def test_before_any_call_there_is_none(
        self, async_db_session: AsyncSession
    ) -> None:
        assert await live_engines.first_word_ms(async_db_session, "qwen3.8:27b") is None


def test_a_call_says_numbers_in_words() -> None:
    """She wrote "1,192" on a call and the voice read it a digit at a time
    (2026-12-16): what is heard is written as it is said."""
    assert "twenty-three thousand" in live_engines.LIVE_CALL_INSTRUCTIONS


def test_a_call_says_when_a_card_is_drawn() -> None:
    """When a card is drawn on a call is this section's alone: held only
    in her own section, mid-prompt, she drew five, three and five cards
    of eight where these closing lines drew seven, six and seven
    (2026-12-19). How long she speaks is her length's."""
    rules = live_engines.LIVE_CALL_INSTRUCTIONS

    assert "go on a card, asked or not" in rules
    # What is said beside one is the card's own text (``cards.SAY``), put
    # here from there: a card's answer says it too, read last, but a
    # script that prints only the card's id never shows it to her.
    assert cards.SAY in rules
    assert "except how you answer" not in rules
    assert "typed answer" not in rules  # her typed section is not in a call's prompt
    # A part she names lights on its card (``cards.draw_card``): a name is
    # not forbidden here, nor is looking up what nobody asked.
    assert "name or row" not in rules and "naming its parts" not in rules
    assert "raises the next question" not in rules
    assert "sentence" not in rules


def test_a_call_does_not_say_her_words_come_before_her_tools() -> None:
    """On a chain call what she writes beside a tool call is never said
    (``cascade.voice.Lines``): the rule no longer says it is heard at
    once, and asks for the whole answer after her last tool."""
    rules = live_engines.LIVE_CALL_INSTRUCTIONS

    assert "said at once" not in rules
    assert "your whole answer after your last tool" in rules
