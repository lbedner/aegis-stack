"""An app's own users may pick the voice they hear from ``AI_USER_VOICES``.

Their choice is kept per user in ``user_voice_choice`` and resolved to an
isolated copy of settings (``profiles.settings_for``) without mutating the
shared running settings, so concurrent users keep their own voice while
Overseer, meetings, the API and the CLI continue to speak the install's.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("app.services.ai.models.voice")

from sqlmodel import select  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from app.core.config import Settings, settings as app_settings  # noqa: E402
from app.services.ai.domains.voice import live_engines, own_voice, profiles  # noqa: E402
from app.services.ai.domains.voice.tts.service import TTSService  # noqa: E402
from app.services.ai.models.voice import (  # noqa: E402
    LiveEngine,
    UserVoiceChoice,
    VoiceProfile,
)
from app.services.ai.service import (  # noqa: E402
    AudioFormat,
    SetVoiceResult,
    SpeechRequest,
    SpeechResult,
    TTSProvider,
    get_user_voice,
    set_user_voice,
)
from tests._session import in_turn, opens, rows_of  # noqa: E402
from tests._voice_catalog import keep_voice_settings, seed_voice_catalog  # noqa: E402


async def _make_profiles(session: AsyncSession) -> tuple[VoiceProfile, VoiceProfile, VoiceProfile]:
    """Seed an active install profile and two extra profiles."""
    active = await profiles.seed_from_settings(session, app_settings)
    assert active is not None
    nova = await profiles.create(
        session,
        name="Nova",
        tts_provider="openai",
        tts_model="tts-1",
        voice="nova",
        tts_speed=1.15,
        extra="Speak briskly.",
    )
    kore = await profiles.create(
        session,
        name="Kore",
        tts_provider="gemini",
        tts_model="gemini-3.8-flash-tts",
        voice="Kore",
        tts_speed=1.0,
    )
    return active, nova, kore


class TestOwnVoiceSetting:
    def test_default_is_empty_and_json_list_parses_from_env(
        self, tmp_path: Any
    ) -> None:
        assert app_settings.AI_USER_VOICES == []
        env = tmp_path / ".env"
        env.write_text('AI_USER_VOICES=["Nova","Kore"]\n')
        loaded = Settings(_env_file=env)
        assert loaded.AI_USER_VOICES == ["Nova", "Kore"]


class TestSetAndGetUserVoice:
    @pytest.fixture(autouse=True)
    def _keep_settings(self, monkeypatch: pytest.MonkeyPatch) -> None:
        keep_voice_settings(monkeypatch)
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", ["Nova", "Kore"])

    @in_turn
    async def test_saves_and_updates_one_row_per_user(
        self, async_db_session: AsyncSession
    ) -> None:
        _, nova, kore = await _make_profiles(async_db_session)

        saved = await set_user_voice(async_db_session, 7, "Nova")
        assert isinstance(saved, SetVoiceResult)
        assert saved.success and saved.voice == "Nova"

        chosen = await get_user_voice(async_db_session, 7)
        assert chosen is not None and chosen.id == nova.id

        # Updating replaces the existing row rather than inserting a second.
        updated = await set_user_voice(async_db_session, 7, "Kore")
        assert updated.success and updated.voice == "Kore"
        rows = await rows_of(async_db_session, UserVoiceChoice)
        assert [(r.owner_user_id, r.voice_profile_id) for r in rows] == [(7, kore.id)]
        assert await get_user_voice(async_db_session, 8) is None

    @in_turn
    @pytest.mark.parametrize(
        ("offered", "name", "reason"),
        [
            ([], "Nova", "not one of the voices on offer"),
            (["Nova"], "Kore", "not one of the voices on offer"),
            (["Nova", "Ghost"], "Ghost", "not a saved voice profile"),
        ],
    )
    async def test_refused_choice_says_why_and_changes_nothing(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        offered: list[str],
        name: str,
        reason: str,
    ) -> None:
        await _make_profiles(async_db_session)
        await set_user_voice(async_db_session, 7, "Nova")
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", offered)

        refused = await set_user_voice(async_db_session, 7, name)

        assert not refused.success
        assert reason in refused.message
        rows = await rows_of(async_db_session, UserVoiceChoice)
        assert len(rows) == 1

    @in_turn
    async def test_removing_choice_leaves_install_and_other_users_alone(
        self, async_db_session: AsyncSession
    ) -> None:
        await _make_profiles(async_db_session)
        before = (app_settings.TTS_PROVIDER, app_settings.TTS_VOICE, app_settings.VOICE_PROFILE)
        await set_user_voice(async_db_session, 7, "Nova")
        await set_user_voice(async_db_session, 8, "Kore")

        removed = await set_user_voice(async_db_session, 7, None)

        assert removed.success and removed.voice == ""
        assert await get_user_voice(async_db_session, 7) is None
        kept = await get_user_voice(async_db_session, 8)
        assert kept is not None and kept.name == "Kore"
        assert (
            app_settings.TTS_PROVIDER,
            app_settings.TTS_VOICE,
            app_settings.VOICE_PROFILE,
        ) == before

    @in_turn
    async def test_deleting_profile_removes_choices_naming_it(
        self, async_db_session: AsyncSession
    ) -> None:
        _, nova, kore = await _make_profiles(async_db_session)
        assert nova.id is not None
        await set_user_voice(async_db_session, 7, "Nova")
        await set_user_voice(async_db_session, 8, "Nova")
        await set_user_voice(async_db_session, 9, "Kore")

        deleted_name = await profiles.delete(async_db_session, nova.id)

        assert deleted_name == "Nova"
        rows = (await async_db_session.exec(select(UserVoiceChoice))).all()
        assert [(r.owner_user_id, r.voice_profile_id) for r in rows] == [(9, kore.id)]

    @in_turn
    @pytest.mark.parametrize("offered", [[], ["Kore"]])
    async def test_choice_that_left_allowlist_is_ignored(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        offered: list[str],
    ) -> None:
        await _make_profiles(async_db_session)
        await set_user_voice(async_db_session, 7, "Nova")
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", offered)

        assert await get_user_voice(async_db_session, 7) is None
        assert (
            await own_voice.voice_settings(async_db_session, 7, app_settings)
            is None
        )


class TestVoiceSettingsAndEngineFit:
    @pytest.fixture(autouse=True)
    def _keep_settings(self, monkeypatch: pytest.MonkeyPatch) -> None:
        keep_voice_settings(monkeypatch)
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", ["Nova", "Kore", "Library"])

    @in_turn
    async def test_settings_for_user_returns_isolated_copy_without_mutating_shared(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _make_profiles(async_db_session)
        await set_user_voice(async_db_session, 7, "Nova")
        monkeypatch.setattr(own_voice, "get_async_session", opens(async_db_session))
        shared_before = (
            app_settings.TTS_PROVIDER,
            app_settings.TTS_MODEL,
            app_settings.TTS_VOICE,
            app_settings.TTS_SPEED,
            app_settings.VOICE_PROFILE,
        )

        copied = await own_voice.settings_for_user(7, app_settings)

        assert copied is not None
        assert copied is not app_settings
        assert (
            copied.TTS_PROVIDER,
            copied.TTS_MODEL,
            copied.TTS_VOICE,
            copied.TTS_SPEED,
            copied.VOICE_PROFILE,
            copied.TTS_INSTRUCTIONS,
        ) == ("openai", "tts-1", "nova", 1.15, "Nova", "Speak briskly.")
        assert (
            app_settings.TTS_PROVIDER,
            app_settings.TTS_MODEL,
            app_settings.TTS_VOICE,
            app_settings.TTS_SPEED,
            app_settings.VOICE_PROFILE,
        ) == shared_before

    @pytest.mark.skipif(
        not live_engines.holds_calls(), reason="this install holds no calls"
    )
    @in_turn
    async def test_misfit_on_realtime_engine_falls_back_to_install(
        self, async_db_session: AsyncSession
    ) -> None:
        await seed_voice_catalog(async_db_session)
        await live_engines.seed_missing(async_db_session)
        await _make_profiles(async_db_session)
        await profiles.create(
            async_db_session,
            name="Library",
            tts_provider="gemini",
            tts_model="gemini-3.8-flash-tts",
            voice="gemini:en-GB-News-K",
        )
        engines = {e.key: e for e in await live_engines.enabled(async_db_session)}
        gemini_live: LiveEngine = engines["gemini-live"]
        gpt_live: LiveEngine = engines["gpt-live"]
        chain_llm = SimpleNamespace(
            mode="chat", model_id="qwen3.8:27b", served_by=SimpleNamespace(slug="ollama")
        )
        chain_engine = SimpleNamespace(key="local-chain", llm=chain_llm)

        # User 7 picked OpenAI Nova -> misfit on Gemini Live, fits GPT-Live and chain.
        await set_user_voice(async_db_session, 7, "Nova")
        assert await own_voice.voice_settings(
            async_db_session, 7, app_settings, engine=gemini_live
        ) is None
        assert (
            await own_voice.voice_settings(
                async_db_session, 7, app_settings, engine=gpt_live
            )
        ).TTS_VOICE == "nova"
        assert (
            await own_voice.voice_settings(
                async_db_session, 7, app_settings, engine=chain_engine
            )
        ).TTS_VOICE == "nova"

        # User 8 picked Gemini prebuilt Kore -> fits Gemini Live, misfit on GPT-Live.
        await set_user_voice(async_db_session, 8, "Kore")
        assert (
            await own_voice.voice_settings(
                async_db_session, 8, app_settings, engine=gemini_live
            )
        ).TTS_VOICE == "Kore"
        assert await own_voice.voice_settings(
            async_db_session, 8, app_settings, engine=gpt_live
        ) is None

        # User 9 picked a Gemini library voice -> Gemini Live speaks only prebuilt 30.
        await set_user_voice(async_db_session, 9, "Library")
        assert await own_voice.voice_settings(
            async_db_session, 9, app_settings, engine=gemini_live
        ) is None


class TestConcurrentVoiceIsolation:
    @in_turn
    async def test_two_users_heard_at_once_keep_their_own_voice(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        keep_voice_settings(monkeypatch)
        monkeypatch.setattr(app_settings, "TTS_PROVIDER", "openai")
        monkeypatch.setattr(app_settings, "TTS_VOICE", "alloy")
        monkeypatch.setattr(app_settings, "AI_USER_VOICES", ["Nova", "Kore"])
        await _make_profiles(async_db_session)
        await set_user_voice(async_db_session, 7, "Nova")
        await set_user_voice(async_db_session, 8, "Kore")
        monkeypatch.setattr(own_voice, "get_async_session", opens(async_db_session))

        seen: list[tuple[str, str, str, str | None]] = []

        class _FakeProvider:
            def __init__(self, provider: TTSProvider, model: str, voice: str) -> None:
                self.provider_type = provider
                self._model = model
                self._voice = voice

            async def synthesize(self, request: Any) -> SpeechResult:
                await asyncio.sleep(0.01)
                seen.append(
                    (self.provider_type.value, self._model, self._voice, request.text)
                )
                return SpeechResult(
                    audio=f"{self._voice}:{request.text}".encode(),
                    format=AudioFormat.WAV,
                    provider=self.provider_type,
                )

        def fake_provider(
            *,
            provider: TTSProvider,
            model: str,
            voice: str,
            **_: Any,
        ) -> _FakeProvider:
            return _FakeProvider(provider, model, voice)

        monkeypatch.setattr(
            "app.services.ai.domains.voice.tts.service.get_tts_provider",
            fake_provider,
        )
        monkeypatch.setattr(TTSService, "_record_usage", lambda *_, **__: asyncio.sleep(0))

        s7, s8 = await asyncio.gather(
            own_voice.settings_for_user(7, app_settings),
            own_voice.settings_for_user(8, app_settings),
        )
        assert s7 is not None and s8 is not None

        r7, r8 = await asyncio.gather(
            TTSService(s7).synthesize(SpeechRequest(text="For seven")),
            TTSService(s8).synthesize(SpeechRequest(text="For eight")),
        )

        assert r7.audio == b"nova:For seven"
        assert r8.audio == b"Kore:For eight"
        assert app_settings.TTS_PROVIDER == "openai"
        assert app_settings.TTS_VOICE == "alloy"
        assert {
            (p, m, v) for p, m, v, _ in seen
        } == {
            ("openai", "tts-1", "nova"),
            ("gemini", "gemini-3.8-flash-tts", "Kore"),
        }
