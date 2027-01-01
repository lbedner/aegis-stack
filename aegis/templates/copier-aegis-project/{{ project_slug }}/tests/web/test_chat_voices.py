"""The voice, switched and tuned from the chat surface.

The composer carries a voice chip beside the model chip; it opens the one
dialog, which lists the voice profiles with a preview each, switches the
active one and holds how every call behaves (what a call runs on is
``test_chat_calls``'). What changes applies to the next thing said, with no
restart. Tested on the Overseer's mount; every mount gets the same routes
under its own path.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.ai import speech
from app.components.web_frontend import chat_surface
from app.components.web_frontend.overseer_ai_common import section_url
from app.components.web_frontend.routes.partials import chat_voices
from app.core import speech_server
from app.core.config import settings
from app.services.ai.domains.voice import (
    call_setup,
    overview,
    profiles,
)
from app.services.ai.domains.voice.catalog import (
    get_tts_model,
    get_tts_provider,
    voice_name,
)
from app.services.ai.domains.voice.tts.config import get_tts_config
from app.services.ai.domains.voice.tts.server import QWEN_BASE
from app.services.ai.models.voice import VoiceProfile
from tests._speech_server import PARAKEET
from tests._voice_settings import A_CLIP
from tests.web import voice_dialog
from tests.web.dom import none, one, oob, select, text, triggers
from tests.web.voice_dialog import SETUP, SPOKEN, VOICES, call_setup_row

client, hx = voice_dialog.client, voice_dialog.hx
keep_settings, voices = voice_dialog.keep_settings, voice_dialog.voices
pytestmark = pytest.mark.usefixtures("voices")


async def _unset(*keys: str) -> dict[str, str | None]:
    """``overview.read_keys`` with no key set anywhere."""
    return dict.fromkeys(keys)


def test_profiles_that_failed_to_load_are_a_banner_in_the_dialog(
    hx: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.ai.service import profiles

    monkeypatch.setattr(profiles, "unloaded", [profiles.UNLOADED])
    assert text(one(hx.get(VOICES).text, "[data-voice-unloaded]")) == profiles.UNLOADED


class TestTheChip:
    def test_the_composer_loads_it(self, client: TestClient) -> None:
        page = client.get("/overseer/services/ai/chat").text
        loader = one(page, "#chat-composer #chat-voice")
        assert loader.get("hx-get") == f"{VOICES}/chip"
        # It sits inside the composer form, whose hx-target is the thread:
        # htmx inherits that, and would replace the whole conversation. A
        # loader names its own target.
        assert loader.get("hx-target") == "this"

    def test_it_names_the_active_voice_and_opens_the_dialog(
        self, hx: TestClient
    ) -> None:
        chip = one(hx.get(f"{VOICES}/chip").text, "button#chat-voice")
        assert text(chip) == "Voice: Marin"
        assert chip.get("hx-get") == VOICES


class TestTheDialog:
    def test_every_voice_and_how_terms_are_said_are_the_overseers(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        """Making, renaming and deleting a voice, and pronunciation, have
        one home, the Voice page: the dialog links there, picking stays."""
        html = hx.get(VOICES).text
        voices_link = one(html, "a[data-manage-voices]")
        said_link = one(html, "a[data-pronunciations]")
        assert voices_link.get("href") == section_url("voice")
        assert said_link.get("href") == section_url("voice", tab="pronunciation")

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_a_step_deep_goes_back_only_by_back(self, hx: TestClient) -> None:
        """A click off or Escape holds a screen with its Back (app.js
        ``held``), so a list or form open there is not lost by mistake;
        the dialog's own first screen still closes either way."""
        none(hx.get(VOICES).text, "[data-dialog-back]")
        back = one(hx.get(f"{VOICES}/setup").text, "[data-dialog-back]")
        assert back.get("hx-get") == VOICES

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_a_preview_shows_what_it_is_doing(self, hx: TestClient) -> None:
        """The same state visuals as the mic (one macro): loading, then an
        equalizer while it plays. A speaker never records."""
        for html in (hx.get(VOICES).text, hx.get(f"{VOICES}/speakers").text):
            for button in select(html, "button[data-speak]"):
                assert button.get("data-state") == "idle"
                drawn = {
                    e.get("data-mic-visual")
                    for e in button.cssselect("[data-mic-visual]")
                }
                assert drawn == {"thinking", "speaking"}

    def test_every_voice_can_be_previewed(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        html = hx.get(f"{VOICES}/speakers").text
        previews = [b.get("data-speak") for b in select(html, "button[data-speak]")]
        assert previews == [
            f"{VOICES}/{v.id}/preview" for v in (voices["marin"], voices["nova"])
        ]


class TestSpeaksAs:
    """The voice in use is the whole of how she sounds: her voice, the
    model that says it and where it runs, on one card; Change lists every
    voice and whether it can be heard now. A liked voice took three
    changes in two places, and a voice with none on the engine in use was
    spoken by that engine's default (2026-12-08)."""

    def test_the_card_names_her_voice_the_model_and_where_it_runs(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        card = one(hx.get(VOICES).text, "[data-speaks-as]")
        model = get_tts_model(SPOKEN["tts_model"])

        assert text(one(card, "[data-name]")) == "Marin"
        assert model is not None
        # Her model is on its way out: the card says so too.
        assert text(one(card, "[data-speaks-line]")) == (
            f"{voice_name('marin')} · {model.name} · {_engine('openai')}"
            f" · retires {model.retires}"
        )
        assert one(card, "button[data-speak]").get("data-speak") == (
            f"{VOICES}/{voices['marin'].id}/preview"
        )

    async def test_change_lists_every_voice_and_whether_it_can_be_heard(
        self,
        hx: TestClient,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A model on its way out says so; a server with no address here
        runs on the Mac only, and one not answering is down: neither is
        offered, as nothing would be heard."""

        async def silent(url: str) -> bool:
            return False

        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        monkeypatch.setattr(settings, "SPEECH_BASE_URL", "http://server:5092/v1")
        monkeypatch.setattr(speech_server, "answers", silent)
        heart = VoiceProfile(
            name="Heart",
            tts_provider="local_server",
            tts_model="kokoro",
            voice="local_server:af_heart",
        )
        lily = VoiceProfile(
            name="Lily",
            tts_provider="mlx_audio",
            tts_model=QWEN_BASE,
            voice=A_CLIP,
        )
        async_db_session.add_all([heart, lily])
        await async_db_session.commit()

        listed = one(hx.get(f"{VOICES}/speakers").text, "[data-voice-list]")
        states = {
            text(one(row, "[data-name]")): row.cssselect("[data-voice-state]")[0].get(
                "data-voice-state"
            )
            for row in select(listed, "[data-voice-profile]")
        }
        picks = [
            text(one(b, "[data-name]")) for b in select(listed, "[data-voice-pick]")
        ]

        assert states == {
            "Marin": call_setup.IN_USE,
            "Nova, plain": call_setup.RETIRING,
            "Heart": overview.DOWN,
            "Lily": overview.MAC_ONLY,
        }
        assert picks == ["Nova, plain"]

    def test_a_voice_whose_key_is_missing_says_which(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(overview, "read_keys", _unset)
        listed = one(hx.get(f"{VOICES}/speakers").text, "[data-voice-list]")
        nova = one(listed, f'[data-voice-profile="{voices["nova"].id}"]')

        assert nova.cssselect("[data-voice-state]")[0].get("data-voice-state") == (
            overview.NEEDS_KEY
        )
        assert "OPENAI_API_KEY missing" in text(nova)
        none(nova, "[data-voice-pick]")

    @pytest.mark.queryspy(threshold=3)  # the request, then its check: 2 by design
    async def test_one_that_cannot_be_heard_is_refused_with_why(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Wherever the pick comes from (Manage's Use, the Overseer, the
        API): a call on it would be silent."""
        monkeypatch.setattr(overview, "read_keys", _unset)
        response = hx.post(f"{VOICES}/{voices['nova'].id}/active")

        assert triggers(response)["toast"]["text"] == "OPENAI_API_KEY missing"
        active = await profiles.active_profile(async_db_session)
        assert active is not None and active.name == "Marin"

    def test_the_dialog_asks_no_engine_until_change_opens_the_list(
        self, hx: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Asking every engine waits on each (up to 2 s for one that is
        asleep): the card needs none of it, and every search and pick in
        the dialog renders it again."""
        asked: list[str] = []

        async def keys(*names: str) -> dict[str, str | None]:
            asked.extend(names)
            return dict.fromkeys(names, "set")

        monkeypatch.setattr(overview, "read_keys", keys)
        html = hx.get(VOICES).text

        assert asked == []
        none(html, "[data-voice-list]")
        loads = one(html, "[data-voice-list-loads]")
        assert loads.get("hx-get") == f"{VOICES}/speakers"


def _engine(provider: str) -> str:
    """A speech provider by name, as the catalog names it."""
    found = get_tts_provider(provider)
    assert found is not None
    return found.name


class TestSwitching:
    async def test_the_next_thing_said_uses_it(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Its engine can be heard (``switch_voice`` refuses one that cannot).
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        response = hx.post(f"{VOICES}/{voices['nova'].id}/active")

        assert response.status_code == 200
        assert settings.TTS_VOICE == "nova"  # applied to the running app
        # on the call setup's model: switching the voice does not move it
        assert settings.TTS_MODEL == "gpt-4o-mini-tts-2025-03-20"
        active = await profiles.active_profile(async_db_session)
        assert active is not None and active.name == "Nova, plain"
        primary, siblings = oob(response.text)
        chip = [e for e in siblings if e.get("id") == "chat-voice"]
        assert [text(e) for e in chip] == ["Voice: Nova, plain"]
        named = [
            text(e)
            for root in primary
            for e in root.cssselect("[data-speaks-as] [data-name]")
        ]
        assert named == ["Nova, plain"]

    def test_a_missing_voice_is_a_404(self, hx: TestClient) -> None:
        assert hx.post(f"{VOICES}/999999/active").status_code == 404


class TestCallSettings:
    """How every call behaves, whichever voice speaks: the call setup's
    form, opened from the dialog."""

    def test_the_dialog_opens_it(self, hx: TestClient) -> None:
        link = one(hx.get(VOICES).text, "[data-call-settings]")
        assert link.get("hx-get") == f"{VOICES}/setup"
        form = one(hx.get(f"{VOICES}/setup").text, "form[data-setup-form]")
        for column in ("stt_model", "reply", "working_sound"):
            one(form, f"select[name={column}]")
        # Kept as it is, unshown, where there are no calls to check in on.
        idle = one(form, "input[name=live_idle_seconds]")
        assert (idle.get("type") != "hidden") is chat_surface.HAS_CALLS
        assert [
            i.get("value") for i in form.cssselect("input[name=live_idle_seconds]")
        ] == ["30"]

    # Each step reads the call setup once (as each request does); the
    # test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    async def test_saving_applies_it(
        self, hx: TestClient, async_db_session: AsyncSession
    ) -> None:
        response = hx.post(
            f"{VOICES}/setup",
            data=_setup_form(stt_model="whisper-1", live_idle_seconds="0"),
        )

        assert response.status_code == 200
        assert (settings.STT_MODEL, settings.VOICE_LIVE_IDLE_SECONDS) == (
            "whisper-1",
            0,  # never
        )
        assert (await call_setup_row(async_db_session)).stt_model == "whisper-1"
        assert settings.TTS_VOICE == "marin"  # the voice untouched

    # Each step reads the call setup once (as each request does); the
    # test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    async def test_a_hearing_model_brings_its_provider(
        self, hx: TestClient, async_db_session: AsyncSession
    ) -> None:
        """Any hearing model can be picked, and it is heard by its own
        provider: an OpenAI model kept beside Parakeet would be asked of
        the hearing server."""
        hx.post(f"{VOICES}/setup", data=_setup_form(stt_model=PARAKEET))

        assert (await call_setup_row(async_db_session)).stt_provider == "hearing_server"

    @pytest.mark.parametrize(
        "change",
        [
            {"stt_model": "ghost"},
            {"live_idle_seconds": "-1"},
            {"live_idle_seconds": "601"},
            {"live_idle_seconds": "soon"},
        ],
    )
    def test_nonsense_is_a_422_that_keeps_the_form(
        self, hx: TestClient, change: dict[str, str]
    ) -> None:
        response = hx.post(f"{VOICES}/setup", data=_setup_form(**change))
        assert response.status_code == 422
        one(response.text, "form[data-setup-form] [role=alert]")


class TestPreviewing:
    def test_a_voice_the_provider_cannot_say_is_a_503(
        self,
        client: TestClient,
        voices: dict[str, VoiceProfile],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """No key, no network: said plainly, as the speech API says it, not
        a crash."""

        class _Unreachable:
            def __init__(self, voice_settings: Any) -> None:
                pass

            async def synthesize(self, request: Any, **_: Any) -> Any:
                raise RuntimeError("the provider refused")

        monkeypatch.setattr(speech, "TTSService", _Unreachable)
        response = client.get(f"{VOICES}/{voices['marin'].id}/preview")
        assert response.status_code == 503

    def test_a_preview_is_that_voice_not_the_active_one(
        self,
        client: TestClient,
        voices: dict[str, VoiceProfile],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        heard: list[Any] = []

        class _TTS:
            def __init__(self, voice_settings: Any) -> None:
                heard.append(voice_settings)

            async def synthesize(self, request: Any, **_: Any) -> Any:
                heard.append(request)
                return SimpleNamespace(audio=b"ID3", media_type="audio/mpeg")

        monkeypatch.setattr(speech, "TTSService", _TTS)
        active = settings.TTS_VOICE
        response = client.get(f"{VOICES}/{voices['nova'].id}/preview")

        assert response.status_code == 200
        assert response.headers["content-type"] == "audio/mpeg"
        preview_settings, request = heard
        heard_on = get_tts_config(preview_settings)
        assert (heard_on.get_voice(), heard_on.get_model()) == (
            "nova",
            "gpt-4o-mini-tts-2025-03-20",
        )
        assert request.text == chat_voices.design.PREVIEW_TEXT
        assert settings.TTS_VOICE == active  # previewing does not switch


def _setup_form(**changes: str) -> dict[str, str]:
    values = {
        "stt_model": SETUP["stt_model"],
        "reply": "live",
        "working_sound": "typing",
        "live_idle_seconds": "30",
    }
    values.update(changes)
    return values
