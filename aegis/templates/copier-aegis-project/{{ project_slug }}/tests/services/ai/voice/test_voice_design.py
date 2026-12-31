"""The voice designer (``design``): a profile's voice picked by who it
sounds like and how it says things, heard unsaved, saved onto the profile.
And the voices where no call is held (``TestNoCalls``)."""

from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import speech_server
from app.core.cache import CacheService
from app.core.config import settings
from app.core.formatting import format_bytes
from app.services.ai.domains.voice import (
    call_setup,
    delivery,
    design,
    fitting,
    live_engines,
    overview,
    profiles,
)
from app.services.ai.domains.voice.catalog import (
    FIXED,
    get_tts_model,
    get_tts_models,
)
from app.services.ai.domains.voice.delivery import compose, of, styled
from app.services.ai.domains.voice.tts import server
from app.services.ai.models.voice import VoiceProfile
from tests._voice_catalog import (
    keep_voice_settings,
    only_profile,
    seed_engines,
    told,
)
from tests._voice_settings import A_CLIP, speaking

# A live call is Pydantic AI's, with a database.
HAS_CALLS = find_spec("app.services.ai.domains.voice.realtime_calls") is not None


@pytest.fixture
async def hers(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> VoiceProfile:
    keep_voice_settings(monkeypatch)
    return await only_profile(async_db_session)


async def _saved(
    session: AsyncSession, hers: VoiceProfile, picked: design.Design
) -> VoiceProfile:
    """Her profile once ``picked`` is saved onto it."""
    await design.save_design(session, hers.id, picked, speaking())
    await session.refresh(hers)
    return hers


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

    await _saved(async_db_session, hers, picked)

    assert (hers.voice, hers.tts_speed) == ("marin", 1.1)
    assert hers.tts_model == "gpt-realtime-2.1-mini"
    assert of(hers) == styled("calm")
    assert settings.TTS_VOICE == "marin"  # in use at once


def test_a_design_is_heard_unsaved_as_it_would_be_said() -> None:
    picked = design.Design(voice="Kore", delivery=styled("newsreader"))
    assert picked.speed == 1.0  # as recorded, unless one is set

    heard = design.design_settings(picked, settings)

    assert (heard.TTS_PROVIDER, heard.TTS_VOICE) == ("gemini", "Kore")
    assert told(heard) == compose(styled("newsreader"))


@pytest.mark.parametrize(
    ("typed", "model", "extra", "speed"),
    [
        ({"model": "tts-1", "extra": " Smile. "}, "tts-1", "Smile.", 1.0),
        # Left blank it is the voice's, and as recorded.
        ({"model": "", "extra": " ", "speed": ""}, None, None, 1.0),
        ({}, None, None, 1.0),
        ({"speed": "0.25"}, None, None, 0.25),
        ({"speed": "4"}, None, None, 4.0),
    ],
)
def test_what_is_typed_is_the_design(
    typed: dict[str, str], model: str | None, extra: str | None, speed: float
) -> None:
    picked, errors = design.parse_design({"voice": "alloy"} | typed)

    assert picked is not None and errors == []
    assert (picked.model, picked.delivery.extra, picked.speed) == (model, extra, speed)


@pytest.mark.parametrize(
    ("typed", "said"),
    [
        ({"voice": "nobody", "pace": "glacial"}, ["Pace: pick one", "Pick a voice"]),
        ({"speed": "fast"}, ["Speed is a number"]),
        ({"speed": "99"}, ["Speed is a number"]),
    ],
)
def test_a_design_from_a_form_says_each_thing_wrong_once(
    typed: dict[str, str], said: list[str]
) -> None:
    picked, errors = design.parse_design({"voice": "alloy"} | typed)

    assert picked is None and len(errors) == len(said)
    assert all(any(word in error for error in errors) for word in said)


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
    marin = design.Design(voice="marin", delivery=styled("calm"), speed=1.1)
    await _saved(async_db_session, hers, marin)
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
                voice=A_CLIP,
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
    calm = styled("calm")
    march = design.Design(
        voice="marin", model="gpt-4o-mini-tts-2025-03-20", delivery=calm
    )
    saved = await _saved(async_db_session, hers, march)
    assert saved.tts_model == "gpt-4o-mini-tts-2025-03-20"

    # tts-1 does not speak marin
    wrong = design.Design(voice="marin", model="tts-1", delivery=calm)
    saved = await _saved(async_db_session, hers, wrong)
    assert saved.tts_model == "gpt-realtime-2.1-mini"


# Each step reads the profile once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_a_voice_for_another_engine_is_spoken_there(
    async_db_session: AsyncSession, hers: VoiceProfile
) -> None:
    """A Gemini voice designed for her moves her onto Gemini, on a model
    that says it: what was designed is what is heard. One voice: her
    OpenAI one goes (her there is another profile)."""
    kore = design.Design(voice="Kore", delivery=styled("calm"))

    saved = await _saved(async_db_session, hers, kore)

    assert (saved.voice, saved.tts_provider) == ("Kore", "gemini")
    assert saved.tts_model in {m.id for m in get_tts_models("gemini")}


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
    saved = await _saved(async_db_session, hers, fast)

    assert view.speed == 1.5 and saved.tts_speed == 1.5


@pytest.mark.parametrize(
    ("typed", "voice"),
    [
        # Each voice by its weight.
        ({}, "bf_emma(2)+af_heart"),
        ({"mix2": "", "weight2": "1"}, "bf_emma(2)+af_heart"),
        # One just picked from the list is that voice, not the old rows'.
        ({"voice": "local_server:af_sky"}, "af_sky"),
        # A voice's "+ Blend" adds it, by 1; a part's remove drops it.
        ({"blend_add": "local_server:jf_alpha"}, "bf_emma(2)+af_heart+jf_alpha"),
        ({"blend_drop": "0"}, "af_heart"),
    ],
)
def test_a_kokoro_voice_is_blended_from_the_rows_drawn_for_it(
    typed: dict[str, str], voice: str
) -> None:
    """The blend rows mix the voice they were drawn for (``blend_of``)."""
    form = {
        "voice": "local_server:bf_emma",
        "blend_of": "local_server:bf_emma",
        "mix0": "bf_emma",
        "weight0": "2",
        "mix1": "af_heart",
        "weight1": "1",
    }

    picked, _ = design.parse_design(form | typed)

    assert picked is not None and picked.voice == f"local_server:{voice}"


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
async def ryan(
    async_db_session: AsyncSession, hers: VoiceProfile, mlx: SimpleNamespace
) -> VoiceProfile:
    """Hers as Ryan, a Qwen speaker, on the fast 0.6B (which ignores her
    delivery)."""
    hers.tts_provider, hers.tts_model = "mlx_audio", server.QWEN_FAST
    hers.voice, hers.extra = "mlx_audio:ryan", "Slowly."
    async_db_session.add(hers)
    await async_db_session.commit()
    return hers


@pytest.mark.queryspy(allow_n_plus_one=True)  # two views in turn
async def test_the_model_step_offers_only_models_that_say_the_voice_with_their_facts(
    async_db_session: AsyncSession, ryan: VoiceProfile, mlx: SimpleNamespace
) -> None:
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


@pytest.mark.queryspy(allow_n_plus_one=True)  # two views in turn
async def test_a_model_that_ignores_delivery_names_the_ones_that_follow_it(
    async_db_session: AsyncSession, ryan: VoiceProfile
) -> None:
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
        A_CLIP,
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


@pytest.mark.skipif(HAS_CALLS, reason="this install holds calls")
class TestNoCalls:
    """A project that ships no calls (LangChain) but has engine rows, as an
    older one does: none is offered, nor held against a voice."""

    @pytest.fixture(autouse=True)
    async def engines(
        self,
        hers: VoiceProfile,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
        await seed_engines(async_db_session)

    async def test_an_engine_cannot_be_picked(
        self, async_db_session: AsyncSession
    ) -> None:
        pick = {"live_engine": live_engines.DEFAULT}
        with pytest.raises(ValueError, match="Nothing in the voice catalog"):
            await overview.use_voice(async_db_session, pick, None)
        setup = await profiles.call_setup(async_db_session)
        assert setup is not None and setup.live_engine == live_engines.DEFAULT

    async def test_every_voice_is_usable(self, async_db_session: AsyncSession) -> None:
        [heard] = await design.profile_summaries(async_db_session)
        assert heard.usable

    async def test_no_engine_is_shown(self, async_db_session: AsyncSession) -> None:
        view = await overview.voice_overview(async_db_session)
        assert not [r for r in view.rows if "live_engine" in (r.use or {})]
        assert "live" not in view.kinds
