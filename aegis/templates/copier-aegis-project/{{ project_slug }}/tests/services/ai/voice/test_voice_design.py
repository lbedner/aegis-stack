"""The voice designer (``design``): a profile's voice picked by who it
sounds like and how it says things, heard unsaved, saved onto the profile."""

from types import SimpleNamespace

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import speech_server
from app.core.cache import CacheService
from app.core.config import settings
from app.core.formatting import format_bytes
from app.services.ai.domains.voice import call_setup, delivery, design, fitting
from app.services.ai.domains.voice.catalog import (
    FIXED,
    get_tts_model,
    get_tts_models,
)
from app.services.ai.domains.voice.delivery import compose, of, styled
from app.services.ai.domains.voice.tts import server
from app.services.ai.models.voice import VoiceProfile
from tests._voice_catalog import keep_voice_settings, only_profile, told
from tests._voice_settings import CLONED


@pytest.fixture
async def hers(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> VoiceProfile:
    keep_voice_settings(monkeypatch)
    return await only_profile(async_db_session)


async def test_the_designer_opens_on_the_profile(
    async_db_session: AsyncSession, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")  # its voices heard
    view = await design.design_view(async_db_session, hers.id, None)

    assert view.voice == "alloy" and view.profile.id == hers.id
    options = view.find.options
    assert {"female", "male", "neutral"} <= {o.value for o in options["gender"]}
    assert "warm" in {o.value for o in options["family"]} and "calm" in view.styles
    assert view.instructions == compose(view.delivery)


# Each step reads the profile once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_saving_puts_the_voice_and_its_delivery_on_the_profile(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """Marin is not spoken on tts-1: saving her moves the profile to a
    model that speaks her. The choices are kept."""
    picked = design.Design(voice="marin", delivery=styled("calm"), speed=1.1)

    await design.save_design(
        async_db_session,
        hers.id,
        picked,
        SimpleNamespace(_stt_service=None, _tts_service=None),
    )
    await async_db_session.refresh(hers)

    assert (hers.voice, hers.tts_speed) == ("marin", 1.1)
    assert hers.tts_model == "gpt-realtime-2.1-mini"
    assert of(hers) == styled("calm")
    assert settings.TTS_VOICE == "marin"  # in use at once


def test_a_design_is_heard_unsaved_as_it_would_be_said() -> None:
    picked = design.Design(voice="Kore", delivery=styled("newsreader"), speed=1.0)

    heard = design.design_settings(picked, settings)

    assert (heard.TTS_PROVIDER, heard.TTS_VOICE) == ("gemini", "Kore")
    assert told(heard) == compose(styled("newsreader"))


def test_a_design_from_a_form_says_what_is_wrong() -> None:
    picked, errors = design.parse_design({"voice": "nobody", "pace": "glacial"})

    assert picked is None and len(errors) == 2


def test_a_style_just_picked_sets_the_dials_then_they_are_yours() -> None:
    form = {"voice": "alloy", "style": "calm", "pace": "brisk", "energy": "high"}

    picked, _ = design.parse_design(form | {"was_style": ""})
    kept, _ = design.parse_design(form | {"was_style": "calm"})

    assert picked is not None and picked.delivery.pace == "slow"
    assert kept is not None and kept.delivery.pace == "brisk"


def test_every_tone_falls_in_one_family() -> None:
    """The designer offers a handful of tone families, not every word a
    provider uses: a tone outside them could never be picked. A voice whose
    provider names no tone (Kokoro's) has none to fall anywhere."""
    from app.services.ai.domains.voice.catalog import get_tts_voices
    from app.services.ai.domains.voice.traits import TONE_FAMILIES, family_of

    for voice in get_tts_voices():
        if voice.tone:
            assert family_of(voice.tone) in TONE_FAMILIES, voice.id


async def test_a_provider_without_its_key_is_one_line_not_its_voices(
    async_db_session: AsyncSession, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")

    view = await design.design_view(async_db_session, hers.id, None, {"filtered": "1"})

    assert view.find.cards
    assert all(v.provider_name != "Gemini" for v in view.find.cards)
    [gemini] = [p for p in view.locked if p.provider_name == "Gemini"]
    assert (gemini.provider_name, gemini.voices, gemini.needs) == (
        "Gemini",
        30,
        "GOOGLE_API_KEY missing",
    )


async def test_each_profile_is_summed_up_as_speaks_as_shows_it(
    async_db_session: AsyncSession,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    await design.save_design(
        async_db_session,
        hers.id,
        design.Design(voice="marin", delivery=styled("calm"), speed=1.1),
        SimpleNamespace(_stt_service=None, _tts_service=None),
    )
    await async_db_session.refresh(hers)
    model = get_tts_model(hers.tts_model or "")

    [summary] = await design.profile_summaries(async_db_session)

    assert model is not None
    assert (
        summary.name,
        summary.voice,
        summary.kind,
        summary.model,
        summary.engine,
        summary.local,
        summary.delivery,
        summary.speed,
        summary.state,
        summary.active,
    ) == (
        "Hers",
        "Marin",
        "OpenAI",
        model.name,
        "OpenAI",
        False,
        "Calm and warm",
        "1.1×",
        call_setup.IN_USE,
        True,
    )


async def test_a_voice_a_server_of_yours_says_its_kind_and_costs_nothing(
    async_db_session: AsyncSession,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Kokoro blend, a Qwen speaker following her delivery, and a clone
    whose model takes none; every engine answers."""

    async def runs(providers: list[object]) -> dict[str, tuple[str, str]]:
        return {}

    monkeypatch.setattr(call_setup, "cannot_run", runs)
    async_db_session.add_all(
        [
            VoiceProfile(
                name="Mix",
                tts_provider="local_server",
                voice="local_server:af_heart+bf_emma",
            ),
            VoiceProfile(
                name="Ryan",
                tts_provider="mlx_audio",
                tts_model=server.QWEN_CUSTOM,
                voice="mlx_audio:ryan",
                extra="Slowly.",
            ),
            VoiceProfile(
                name="Lily",
                tts_provider="mlx_audio",
                tts_model=server.QWEN_BASE,
                voice=CLONED,
                extra="Slowly.",
            ),
        ]
    )
    await async_db_session.commit()

    found = {s.name: s for s in await design.profile_summaries(async_db_session)}

    assert {
        name: (s.kind, s.local, s.delivery, s.speed, s.cost, s.state)
        for name, s in found.items()
        if name != "Hers"
    } == {
        "Mix": ("blend", True, "Plain", "1×", "free", call_setup.READY),
        "Ryan": ("Qwen speaker", True, "Follows", FIXED, "free", call_setup.READY),
        "Lily": (
            "clone",
            True,
            delivery.IGNORED,
            FIXED,
            "free",
            call_setup.READY,
        ),
    }


@pytest.mark.queryspy(allow_n_plus_one=True)  # three makes in turn, each reads names
async def test_a_new_profile_starts_blank_and_a_duplicate_copies_its_row(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """New starts at step 1 with nothing of the one in use; Duplicate is
    how a profile is copied."""
    hers.extra = "Slowly."
    async_db_session.add(hers)
    await async_db_session.commit()

    made = await design.make_profile(async_db_session, "Fresh")
    copied = await design.duplicate_profile(async_db_session, hers.id)
    again = await design.duplicate_profile(async_db_session, hers.id)

    assert (made.extra, made.is_active) == (None, False)
    assert (copied.name, copied.voice, copied.extra, copied.is_active) == (
        "Hers copy",
        hers.voice,
        "Slowly.",
        False,
    )
    assert again.name == "Hers copy 2"


async def test_the_voices_models_are_offered_each_saying_if_it_takes_instructions(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """Alloy is spoken on tts-1 (the profile's) and on gpt-4o-mini-tts:
    only the second follows delivery instructions."""
    view = await design.design_view(async_db_session, hers.id, None)

    assert view.model == "tts-1"
    takes = {m.id: m.instructions for m in view.models}
    assert takes["tts-1"] is False and takes["gpt-4o-mini-tts"] is True


# Each step reads the profile once (as each request does); the
# test takes 4 on purpose, so 5 would be one read too many.
@pytest.mark.queryspy(threshold=5)
async def test_a_model_picked_is_kept_and_one_that_cannot_speak_the_voice_is_not(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    noop = SimpleNamespace(_stt_service=None, _tts_service=None)
    march = design.Design(
        voice="marin", model="gpt-4o-mini-tts-2025-03-20", delivery=styled("calm")
    )
    await design.save_design(async_db_session, hers.id, march, noop)
    assert await _speaks_on(async_db_session, hers) == "gpt-4o-mini-tts-2025-03-20"

    wrong = design.Design(voice="marin", model="tts-1", delivery=styled("calm"))
    await design.save_design(async_db_session, hers.id, wrong, noop)
    # tts-1 does not speak marin
    assert await _speaks_on(async_db_session, hers) == "gpt-realtime-2.1-mini"


# Each step reads the profile once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_a_voice_for_another_engine_is_spoken_there(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """A Gemini voice designed for her moves her onto Gemini, on a model
    that says it: what was designed is what is heard. One voice: her
    OpenAI one goes (her there is another profile)."""
    noop = SimpleNamespace(_stt_service=None, _tts_service=None)
    kore = design.Design(voice="Kore", delivery=styled("calm"))

    await design.save_design(async_db_session, hers.id, kore, noop)
    await async_db_session.refresh(hers)

    assert hers.voice == "Kore"
    assert hers.tts_provider == "gemini"
    assert await _speaks_on(async_db_session, hers) in {
        m.id for m in get_tts_models("gemini")
    }


async def _speaks_on(session: AsyncSession, hers: VoiceProfile) -> str | None:
    await session.refresh(hers)
    return hers.tts_model


async def test_an_accent_the_model_cannot_steer_is_left_to_the_voice(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """Gemini takes the accent from the voice: asking it for one in the
    instructions would only be read as style, so it is not sent."""
    british = styled("calm").model_copy(update={"accent": "british"})
    picked = design.Design(voice="Kore", model="gemini-3.8-flash-tts", delivery=british)

    view = await design.design_view(async_db_session, hers.id, picked)

    assert view.steers_accent is False and "Accent" not in view.instructions
    heard = design.design_settings(picked, settings)
    assert "Accent" not in told(heard)


def test_a_design_refuses_a_voice_or_speed_there_is_not() -> None:
    """``Design`` checks itself, so the API's save (the Flet editor's,
    a body parsed straight into it) refuses what the form does."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="Pick a voice"):
        design.Design(voice="nobody", delivery=styled("calm"))
    with pytest.raises(ValidationError, match="Speed is a number"):
        design.Design(voice="marin", delivery=styled("calm"), speed=10)


# Each step reads the profile once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_the_speed_is_the_models_own(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """A speed past what the model takes is shown and saved as its most,
    not shown as one thing and spoken as another."""
    fast = design.Design(
        voice="marin", model="gpt-realtime-2.1-mini", delivery=styled("calm"), speed=2.0
    )

    view = await design.design_view(async_db_session, hers.id, fast)
    await design.save_design(
        async_db_session,
        hers.id,
        fast,
        SimpleNamespace(_stt_service=None, _tts_service=None),
    )
    await async_db_session.refresh(hers)

    assert view.speed == 1.5 and hers.tts_speed == 1.5


def test_a_kokoro_voice_is_blended_from_the_rows_drawn_for_it() -> None:
    """The blend rows mix the voice they were drawn for (``blend_of``),
    each voice by its weight; a voice just picked from the list is that
    voice, not the old rows' blend."""
    form = {
        "voice": "local_server:bf_emma",
        "blend_of": "local_server:bf_emma",
        "mix0": "bf_emma",
        "weight0": "2",
        "mix1": "af_heart",
        "weight1": "1",
        "mix2": "",
        "weight2": "1",
    }

    picked, _ = design.parse_design(form)
    other, _ = design.parse_design(form | {"voice": "local_server:af_sky"})

    assert picked is not None and picked.voice == "local_server:bf_emma(2)+af_heart"
    assert other is not None and other.voice == "local_server:af_sky"


def test_a_voice_is_added_to_the_blend_or_dropped_from_it() -> None:
    """A voice's "+ Blend" adds it, by 1; a part's remove drops it."""
    form = {
        "voice": "local_server:bf_emma(2)+af_heart",
        "blend_of": "local_server:bf_emma(2)+af_heart",
        "mix0": "bf_emma",
        "weight0": "2",
        "mix1": "af_heart",
        "weight1": "1",
    }

    added, _ = design.parse_design(form | {"blend_add": "local_server:jf_alpha"})
    dropped, _ = design.parse_design(form | {"blend_drop": "0"})

    assert added is not None
    assert added.voice == "local_server:bf_emma(2)+af_heart+jf_alpha"
    assert dropped is not None and dropped.voice == "local_server:af_heart"


def test_clone_makes_the_picked_kokoro_voice_a_qwen_clone() -> None:
    picked, _ = design.parse_design({"voice": "local_server:bf_lily", "clone": "1"})
    kept, _ = design.parse_design({"voice": "alloy", "clone": "1"})

    assert picked is not None and picked.voice == CLONED
    assert kept is not None and kept.voice == "alloy"  # OpenAI's are not cloned


# Each step reads the profile once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_saving_a_clone_keeps_the_clip_it_was_heard_with(
    async_db_session: AsyncSession,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
    renders: list[str],
) -> None:
    from app.core.storage import get_storage
    from app.services.ai.domains.voice.delivery import Delivery
    from app.services.ai.domains.voice.tts import cloning

    held: list[bool] = []
    rendered = cloning.render

    async def render(source: str) -> bytes:
        # A render is a network call: made before the save takes the lock.
        held.append(async_db_session.in_transaction())
        return await rendered(source)

    monkeypatch.setattr(cloning, "render", render)
    picked = design.Design(voice=CLONED, delivery=Delivery())

    await design.save_design(
        async_db_session,
        hers.id,
        picked,
        SimpleNamespace(_stt_service=None, _tts_service=None),
    )
    await async_db_session.refresh(hers)

    saved, _, key = (hers.voice or "").partition("@")
    assert saved == CLONED
    assert await get_storage().get(key) == f"RIFF-{renders[0]}".encode()
    assert held == [False]


async def test_a_clone_used_from_the_voices_table_keeps_its_clip_too(
    async_db_session: AsyncSession, hers: VoiceProfile, renders: list[str]
) -> None:
    """Use on a clone's row saves it as Save does: a later process hears
    the clip it was heard with, not a new render."""
    from app.core.storage import get_storage
    from app.services.ai.domains.voice import overview

    await overview.use_voice(
        async_db_session,
        {"tts_voice": CLONED},
        SimpleNamespace(_stt_service=None, _tts_service=None),
    )
    await async_db_session.refresh(hers)

    saved, _, key = (hers.voice or "").partition("@")
    assert saved == CLONED
    assert key and await get_storage().get(key) == f"RIFF-{renders[0]}".encode()


@pytest.fixture
def mlx(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """An mlx-audio server holding the 1.7B on disk, not the 0.6B (``held``),
    each time it is asked kept (``asked``)."""
    monkeypatch.setattr(settings, "MLX_AUDIO_BASE_URL", "http://mlx:8881/v1")
    cache = CacheService()
    monkeypatch.setattr(fitting, "get_cache", lambda: cache)
    it = SimpleNamespace(held={server.QWEN_CUSTOM: 3 * 2**30}, asked=[])

    async def on_disk(url: str, route: str) -> dict[str, int]:
        it.asked.append(url)
        return it.held

    monkeypatch.setattr(speech_server, "cached", on_disk)
    return it


@pytest.fixture
def ryan(hers: VoiceProfile, mlx: SimpleNamespace) -> VoiceProfile:
    """Hers as Ryan, a Qwen speaker, on the fast 0.6B (which ignores her
    delivery)."""
    hers.tts_provider, hers.tts_model = "mlx_audio", server.QWEN_FAST
    hers.voice, hers.extra = "mlx_audio:ryan", "Slowly."
    return hers


async def test_the_model_step_offers_only_models_that_say_the_voice_with_their_facts(
    async_db_session: AsyncSession, ryan: VoiceProfile, mlx: SimpleNamespace
) -> None:
    async_db_session.add(ryan)
    await async_db_session.commit()

    view = await design.design_view(async_db_session, ryan.id, None)

    again = await design.design_view(async_db_session, ryan.id, None)

    facts = {m.id: m.facts.split(" · ") for m in view.models}
    assert set(facts) == {server.QWEN_FAST, server.QWEN_CUSTOM}
    assert facts[server.QWEN_CUSTOM] == [
        delivery.TAKES,
        FIXED,
        call_setup.FREE,
        f"{format_bytes(3 * 2**30)}, downloaded",
    ]
    assert facts[server.QWEN_FAST][0] == delivery.IGNORES
    assert facts[server.QWEN_FAST][-1] == "downloads on first use"
    assert "model" in view.steps and again.models == view.models
    assert len(mlx.asked) == 1  # the server asked once, not on every redraw


async def test_a_server_holding_nothing_says_each_model_downloads_first(
    async_db_session: AsyncSession, ryan: VoiceProfile, mlx: SimpleNamespace
) -> None:
    mlx.held = {}
    async_db_session.add(ryan)
    await async_db_session.commit()

    view = await design.design_view(async_db_session, ryan.id, None)

    assert all(m.facts.endswith("downloads on first use") for m in view.models)


def test_with_no_model_to_choose_the_model_step_lands_on_delivery() -> None:
    fit = fitting.fit_steps([])

    assert ("model" in fit["steps"], fit["spoken_on"]) == (False, "")
    assert fit["lands"] == {
        "voice": "voice",
        "model": "delivery",
        "delivery": "delivery",
        "review": "review",
    }
    assert fit["around"]["voice"] == (None, "delivery")  # Next skips it


async def test_a_model_that_ignores_delivery_names_the_ones_that_follow_it(
    async_db_session: AsyncSession, ryan: VoiceProfile
) -> None:
    async_db_session.add(ryan)
    await async_db_session.commit()

    view = await design.design_view(async_db_session, ryan.id, None)
    on_custom = await design.design_view(
        async_db_session,
        ryan.id,
        design.Design(
            voice=ryan.voice,
            model=server.QWEN_CUSTOM,
            delivery=delivery.Delivery(extra="Slowly."),
            speed=1.0,
        ),
    )

    fast, custom = (get_tts_model(m) for m in (server.QWEN_FAST, server.QWEN_CUSTOM))
    assert fast is not None and custom is not None
    assert view.ignores == (
        f"{fast.name} ignores delivery: pick {custom.name} to use these"
    )
    assert on_custom.ignores == ""


async def test_a_voice_only_one_model_says_is_spoken_on_it_unasked(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    hers.tts_provider, hers.tts_model, hers.voice = (
        "mlx_audio",
        server.QWEN_BASE,
        CLONED,
    )
    async_db_session.add(hers)
    await async_db_session.commit()

    view = await design.design_view(async_db_session, hers.id, None)

    [only] = view.models
    assert only.id == server.QWEN_BASE
    assert "model" not in view.steps  # spoken on it unasked
    assert view.spoken_on == f"Spoken on {only.name} · {only.facts}"
    assert view.ignores.endswith("and no model that says this voice follows it")
    assert view.writes  # how she words things holds on any model
