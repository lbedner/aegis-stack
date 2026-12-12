"""The voice and the call setup live in the database.

How the assistant sounds is a row the app changes (the voice profile), and
so is what a call hears and runs on (the call setup), the way the active
model is: switching or editing either changes the next thing said, with no
.env edit and no restart. .env only seeds them. A voice is the whole of how
she sounds: the engine and model that say her are its own.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.ai.domains.voice import profiles
from app.services.ai.domains.voice.models import DEFAULT_TTS_MODELS, TTSProvider
from app.services.ai.domains.voice.tts.server import QWEN_BASE, QWEN_CUSTOM
from app.services.ai.models.voice import CallSetup, VoiceProfile
from tests._voice_settings import A_CLIP


def _settings(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "STT_PROVIDER": "openai_whisper",
        "STT_MODEL": "gpt-transcribe",
        "TTS_PROVIDER": "openai",
        "TTS_MODEL": "gpt-4o-mini-tts-2025-03-20",
        "TTS_VOICE": "marin",
        "TTS_SPEED": 1.2,
        "TTS_INSTRUCTIONS": "Voice Affect: Warm.",
        "TTS_DELIVERY": None,
        "VOICE_REPLY": "live",
        "VOICE_WORKING_SOUND": "typing",
        "VOICE_LIVE_IDLE_SECONDS": 30,
        "VOICE_LIVE_ENGINE": "gpt-live",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class TestSeeding:
    # Each step reads the call setup once (as each request does); the
    # test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    async def test_the_first_voice_and_setup_are_whatever_env_says(
        self, async_db_session: AsyncSession
    ) -> None:
        seeded = await profiles.seed_from_settings(async_db_session, _settings())
        setup = await profiles.call_setup(async_db_session)

        assert seeded is not None and seeded.is_active
        assert seeded.voice == "marin"
        assert (seeded.tts_provider, seeded.tts_model) == (
            "openai",
            "gpt-4o-mini-tts-2025-03-20",
        )
        assert (seeded.tts_speed, seeded.extra) == (
            1.2,
            "Voice Affect: Warm.",
        )
        assert setup is not None
        assert (setup.stt_model, setup.live_engine) == ("gpt-transcribe", "gpt-live")

    async def test_a_first_voice_with_none_in_env_names_its_engines_default(
        self, async_db_session: AsyncSession
    ) -> None:
        """A profile always names its voice: what speaks is what is shown."""
        seeded = await profiles.seed_from_settings(
            async_db_session, _settings(TTS_VOICE=None)
        )

        assert seeded is not None and seeded.voice == "alloy"

    # Seeds twice on purpose (that is the behaviour under test), then reads
    # the setup back: three reads of it; four would be an N+1.
    @pytest.mark.queryspy(threshold=4)
    async def test_seeding_never_touches_existing_rows(
        self, async_db_session: AsyncSession
    ) -> None:
        await profiles.seed_from_settings(async_db_session, _settings())
        again = await profiles.seed_from_settings(
            async_db_session, _settings(TTS_VOICE="nova", TTS_MODEL="tts-1")
        )

        assert again is None
        assert [
            (p.voice, p.tts_model)
            for p in await profiles.list_profiles(async_db_session)
        ] == [("marin", "gpt-4o-mini-tts-2025-03-20")]
        assert await profiles.call_setup(async_db_session) is not None


class TestActivating:
    # Calls the same function twice on purpose (that is the behaviour under
    # test), so each of its reads runs exactly twice; three would be an N+1.
    @pytest.mark.queryspy(threshold=3)
    async def test_exactly_one_profile_is_active(
        self, async_db_session: AsyncSession
    ) -> None:
        first = await profiles.seed_from_settings(async_db_session, _settings())
        assert first is not None
        second = await profiles.create(
            async_db_session,
            name="Nova, plain",
            voice="nova",
        )

        await profiles.activate(async_db_session, second.id)

        active = await profiles.active_profile(async_db_session)
        assert active is not None and active.id == second.id
        assert [
            p.name
            for p in await profiles.list_profiles(async_db_session)
            if p.is_active
        ] == ["Nova, plain"]

    async def test_a_new_voice_sounds_like_the_active_one_designer_choices_too(
        self, async_db_session: AsyncSession
    ) -> None:
        seeded = await profiles.seed_from_settings(async_db_session, _settings())
        assert seeded is not None and seeded.id is not None
        await profiles.update(async_db_session, seeded.id, style="calm", pace="slow")

        made = await profiles.create(
            async_db_session, name="Faster", like=seeded, tts_speed=1.4
        )

        assert made.tts_speed == 1.4
        assert made.voice == "marin"
        assert (made.style, made.pace) == ("calm", "slow")
        assert not made.is_active

    # Calls the same function twice on purpose (that is the behaviour under
    # test), so each of its reads runs exactly twice; three would be an N+1.
    @pytest.mark.queryspy(threshold=3)
    async def test_names_are_unique(self, async_db_session: AsyncSession) -> None:
        await profiles.seed_from_settings(async_db_session, _settings())
        await profiles.create(async_db_session, name="Faster")
        with pytest.raises(profiles.VoiceProfileError):
            await profiles.create(async_db_session, name="Faster")


class TestDeleting:
    async def test_a_voice_not_in_use_can_go(
        self, async_db_session: AsyncSession
    ) -> None:
        await profiles.seed_from_settings(async_db_session, _settings())
        nova = await profiles.create(async_db_session, name="Nova", voice="nova")

        assert await profiles.delete(async_db_session, nova.id) == "Nova"

        names = [p.name for p in await profiles.list_profiles(async_db_session)]
        assert names == [profiles.SEEDED_NAME]

    async def test_the_voice_in_use_is_refused(
        self, async_db_session: AsyncSession
    ) -> None:
        seeded = await profiles.seed_from_settings(async_db_session, _settings())
        assert seeded is not None and seeded.id is not None

        with pytest.raises(profiles.VoiceProfileError, match="in use"):
            await profiles.delete(async_db_session, seeded.id)

        assert await profiles.active_profile(async_db_session) is not None

    async def test_one_already_gone_says_so(
        self, async_db_session: AsyncSession
    ) -> None:
        with pytest.raises(profiles.VoiceProfileError, match=profiles.GONE):
            await profiles.delete(async_db_session, 999_999)


class TestPickingAModel:
    """What a call hears and runs on is the setup's; what speaks her is the
    voice's own."""

    # Seeds, then makes three picks on purpose, each reading the setup or
    # the voice once: four reads of each; five would be an N+1.
    @pytest.mark.queryspy(threshold=5)
    async def test_speaking_is_the_voices_hearing_and_calling_the_setups(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _settings()
        seeded = await profiles.seed_from_settings(async_db_session, settings)
        assert seeded is not None

        spoken = await profiles.speak_with(
            async_db_session, settings, "gpt-4o-mini-tts-2025-12-15"
        )
        await profiles.hear_with(async_db_session, settings, "whisper-1")
        setup = await profiles.set_up(async_db_session, settings, live_engine="x")

        assert (spoken.id, spoken.tts_provider, spoken.tts_model) == (
            seeded.id,
            "openai",
            "gpt-4o-mini-tts-2025-12-15",
        )
        assert (setup.stt_model, setup.live_engine) == ("whisper-1", "x")

    @pytest.mark.parametrize("model", ["kokoro", "tts-1"])
    async def test_a_speaking_model_that_cannot_say_her_is_refused(
        self, async_db_session: AsyncSession, model: str
    ) -> None:
        """Another voice would speak, not her (2026-12-08: Serena spoke for
        a voice with none on mlx-audio): another engine, or a model of hers
        that does not say marin. Her there is another profile."""
        settings = _settings()
        await profiles.seed_from_settings(async_db_session, settings)

        with pytest.raises(profiles.VoiceProfileError, match="another profile"):
            await profiles.speak_with(async_db_session, settings, model)

    async def test_a_voice_given_is_spoken_on_its_engine(
        self, async_db_session: AsyncSession
    ) -> None:
        """A clone given to a voice on OpenAI moves her to mlx-audio, on the
        one model that says a clone: picking a voice is hearing it
        (2026-12-08: a liked clone took a switch, a model change and
        knowing Base is the cloning model)."""
        seeded = await profiles.seed_from_settings(async_db_session, _settings())
        assert seeded is not None

        spoken = await profiles.give_voice(
            async_db_session, seeded, A_CLIP, QWEN_CUSTOM
        )

        assert (spoken.tts_provider, spoken.tts_model, spoken.voice) == (
            "mlx_audio",
            QWEN_BASE,
            A_CLIP,
        )

    async def test_switching_voices_switches_what_speaks(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _settings()
        await profiles.seed_from_settings(async_db_session, settings)
        lily = await profiles.create(
            async_db_session,
            name="Lily",
            tts_provider="mlx_audio",
            tts_model=QWEN_BASE,
            voice=A_CLIP,
        )
        service = SimpleNamespace(_stt_service=None, _tts_service=None)

        rows = await profiles.activate(async_db_session, lily.id)  # type: ignore[arg-type]
        profiles.apply(next(p for p in rows if p.is_active), settings, service)

        assert (settings.TTS_PROVIDER, settings.TTS_MODEL, settings.TTS_VOICE) == (
            "mlx_audio",
            QWEN_BASE,
            A_CLIP,
        )


class TestApplying:
    """The setup and the voice land on the running settings, and the speech
    services, which read their config once, are dropped so the next call
    rebuilds."""

    def test_the_voice_is_the_one_spoken(self) -> None:
        settings = _settings()
        service = SimpleNamespace(_stt_service=object(), _tts_service=object())
        voice = VoiceProfile(
            name="Nova",
            tts_provider="local_server",
            tts_model="kokoro",
            voice="local_server:af_heart",
            tts_speed=1.0,
        )
        setup = CallSetup(reply="answer", working_sound="none")

        profiles.apply(voice, settings, service, setup)

        assert (settings.TTS_VOICE, settings.TTS_MODEL, settings.TTS_SPEED) == (
            "local_server:af_heart",
            "kokoro",
            1.0,
        )
        assert settings.TTS_INSTRUCTIONS is None
        assert (settings.VOICE_REPLY, settings.VOICE_WORKING_SOUND) == (
            "answer",
            "none",
        )
        assert service._stt_service is None and service._tts_service is None


class TestAtStartup:
    async def test_a_fresh_install_runs_on_its_env_voice(
        self, async_db_session: AsyncSession
    ) -> None:
        settings = _settings()
        service = SimpleNamespace(_stt_service=None, _tts_service=None)

        active = await profiles.load_active(async_db_session, settings, service)

        assert active is not None and active.name == profiles.SEEDED_NAME
        assert settings.TTS_VOICE == "marin"

    # Seeds, changes the setup and loads on purpose, each reading the setup
    # once: three reads of it; four would be an N+1.
    @pytest.mark.queryspy(threshold=4)
    async def test_after_that_the_tables_win_over_env(
        self, async_db_session: AsyncSession
    ) -> None:
        await profiles.seed_from_settings(async_db_session, _settings())
        nova = await profiles.create(async_db_session, name="Nova", voice="nova")
        await profiles.activate(async_db_session, nova.id)
        await profiles.set_up(async_db_session, _settings(), reply="answer")
        settings = _settings()  # .env still says marin, live
        service = SimpleNamespace(_stt_service=object(), _tts_service=object())

        await profiles.load_active(async_db_session, settings, service)

        assert (settings.TTS_VOICE, settings.VOICE_REPLY) == ("nova", "answer")
        assert service._tts_service is None

    async def test_profiles_that_fail_to_load_are_said_not_only_logged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """.env's voice speaks instead: the voice screens say so."""
        from app.components.backend.startup import voice_profile

        async def broken(*_: Any) -> None:
            raise RuntimeError("no such table: voice_profile")

        monkeypatch.setattr(profiles, "unloaded", [])
        monkeypatch.setattr(profiles, "load_active", broken)

        await voice_profile.startup_hook()

        assert profiles.unloaded == [profiles.UNLOADED]


# Reads the active voice twice on purpose (before and after one is made),
# so each read of the rows it loads runs exactly twice.
@pytest.mark.queryspy(allow_n_plus_one=True)
async def test_anything_headless_speaks_in_the_active_voice(
    async_db_session: AsyncSession,
) -> None:
    """A worker or the CLI never runs the webserver's startup, which puts
    the active profile on the settings: they read it here."""
    from app.core.config import settings

    assert await profiles.active_settings(async_db_session, settings) is settings
    async_db_session.add(
        VoiceProfile(
            name="Hers",
            is_active=True,
            tts_provider=settings.TTS_PROVIDER,
            voice="nova",
        )
    )
    await async_db_session.commit()

    spoken = await profiles.active_settings(async_db_session, settings)

    assert spoken.TTS_VOICE == "nova" and settings.TTS_VOICE != "nova"


async def test_a_model_the_hearing_server_listed_can_be_picked_on_the_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its choices are read when asked: the server's models come in after start."""
    from app.services.ai.domains.voice import get_stt_models
    from app.services.ai.domains.voice.stt import server
    from tests import _speech_server as speaking

    speaking.unasked(
        monkeypatch, server, "HEARING_BASE_URL", "http://localhost:8010/v1"
    )
    speaking.serving(monkeypatch, speaking.SPEACHES)
    await speaking.listed(get_stt_models, server.PROVIDER_ID)

    assert speaking.WHISPER in {c["id"] for c in profiles.form_choices()["stt_model"]}
    _, errors = profiles.parse_form({"stt_model": speaking.WHISPER})
    assert not [e for e in errors if e.startswith("stt model")]


@pytest.mark.parametrize(
    ("voice", "model", "spoken"),
    [
        # A clone is spoken only on Base, whatever model the setup is on.
        (A_CLIP, QWEN_CUSTOM, QWEN_BASE),
        # A speaker, which Base cannot say: the provider's own model.
        ("mlx_audio:serena", QWEN_BASE, DEFAULT_TTS_MODELS[TTSProvider.MLX_AUDIO]),
        (
            "mlx_audio:serena",
            QWEN_CUSTOM,
            QWEN_CUSTOM,
        ),  # kept where it speaks the voice
    ],
)
def test_a_profile_speaks_on_a_model_that_speaks_its_voice(
    voice: str, model: str, spoken: str
) -> None:
    """The model in use is kept where it speaks the voice; else the voice's
    own: a provider's models need not share their voices."""
    from app.core.config import settings
    from app.services.ai.domains.voice.tts.config import get_tts_config

    profile = VoiceProfile(
        name="Her",
        tts_provider="mlx_audio",
        tts_model=model,
        voice=voice,
    )

    assert (
        get_tts_config(profiles.settings_for(profile, settings)).get_model() == spoken
    )


def test_a_profile_brings_how_she_words_things_onto_the_settings() -> None:
    """A call reads her wording off the settings sounding as her."""
    from app.core.config import settings
    from app.services.ai.domains.voice.delivery import Delivery

    picked = Delivery(writes="british")
    her = VoiceProfile(name="Her", **picked.model_dump())

    on = profiles.settings_for(her, settings)
    assert on.TTS_DELIVERY == picked.model_dump()
    assert on.TTS_INSTRUCTIONS is None  # put together where it is said


def test_a_voice_written_by_hand_speaks_its_own_words() -> None:
    """No dial picked: its delivery is its text as written, with nothing
    put together from the choices."""
    from app.core.config import settings

    her = VoiceProfile(name="Her", voice="alloy", extra="Speak like a lighthouse.")

    on = profiles.settings_for(her, settings)
    assert (on.TTS_INSTRUCTIONS, on.TTS_DELIVERY) == ("Speak like a lighthouse.", None)
