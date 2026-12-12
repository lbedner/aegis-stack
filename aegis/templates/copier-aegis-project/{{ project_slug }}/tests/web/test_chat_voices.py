"""The voice, switched and tuned from the chat surface.

The composer carries a voice chip beside the model chip; it opens the one
dialog, which picks what a call runs on (the call setup), lists the voice
profiles with a preview each, switches the active one, makes a new one from
the active, and renames one. What changes applies to the next thing said,
with no restart; picking a model never changes the voice. Tested on the Overseer's
mount; every mount gets the same routes under its own path.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.backend.api.ai import speech
from app.components.web_frontend import chat_calls
from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.components.web_frontend.routes.partials import chat_voices
from app.core import speech_server
from app.core.config import settings
from app.services.ai.domains.voice import (
    call_setup,
    live_engines,
    overview,
    profiles,
    pronunciations,
    queries,
    spoken,
)
from app.services.ai.domains.voice.catalog import (
    get_tts_model,
    get_tts_provider,
    voice_name,
)
from app.services.ai.domains.voice.tts.config import get_tts_config
from app.services.ai.domains.voice.tts.server import QWEN_BASE
from app.services.ai.models.voice import CallSetup, VoiceProfile
from tests._session import opens
from tests._speech_server import PARAKEET
from tests._voice_catalog import keep_voice_settings, no_voices
from tests._voice_settings import A_CLIP
from tests.web.dom import none, one, oob, select, text, triggers
from tests.web.overseer import AI, on_session, sign_in, status_with

VOICES = f"{OVERSEER.path}/voices"
# A realtime model a live call can run on.
LIVE = "gemini-3.8-live"
# A local chat model, which a call runs on as a cascade.
LOCAL = "qwen3.8:27b"
# A cloud chat model that calls tools, which a call runs on as a cascade too.
CLOUD = "claude-sonnet-5"


@pytest.fixture
def client(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession
) -> TestClient:
    """Signed in to the Overseer, on the test's own session: the routes and
    the assertions read one database."""
    on_session(app, async_db_session)
    monkeypatch.setattr(chat_voices, "get_async_session", opens(async_db_session))
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


@pytest.fixture
def hx(client: TestClient) -> TestClient:
    client.headers["HX-Request"] = "true"
    return client


@pytest.fixture(autouse=True)
def _restore_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switching a profile writes the running settings; each test puts
    them back."""
    keep_voice_settings(monkeypatch)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The realtime models a call can reach, and what calls run on: the
    last of these picks."""
    from app.components.web_frontend import chat_models as models

    picked: list[str] = []
    # Each one's engine: its catalog model's title, vendor and mode, and
    # what its row steers, as seeded.
    engines = {
        LIVE: ("Gemini Live", "google", "realtime", live_engines.GEMINI_LIVE),
        "gpt-realtime-2.1": (
            "GPT Realtime 2.1",
            "openai",
            "realtime",
            live_engines.OPENAI_STEERS,
        ),
        LOCAL: ("Qwen 3.8 27B", "llamacpp", "chat", []),
    }

    async def catalog(mode: str | None = "chat") -> list[dict[str, Any]]:
        realtime = [
            {"model_id": LIVE, "title": "Gemini Live", "vendor": "google"},
            {
                "model_id": "gpt-realtime-2.1",
                "title": "GPT Realtime 2.1",
                "vendor": "openai",
                "input_price": 4.0,
                "output_price": 16.0,
            },
            # A dated snapshot of the one above: one row with it.
            {
                "model_id": "gpt-realtime-2.1-2026-08-28",
                "title": "GPT Realtime 2.1 2026 08 28",
                "vendor": "openai",
            },
        ]
        chat = [
            {
                "model_id": LOCAL,
                "title": "Qwen 3.8 27B",
                "vendor": "llamacpp",
                "supports_tools": True,
            },
            {
                "model_id": "tiny:1b",
                "title": "Tiny",
                "vendor": "llamacpp",
                "supports_tools": False,
            },
            {"model_id": "gpt-5.5", "title": "GPT-5.5", "vendor": "openai"},
            {
                "model_id": CLOUD,
                "title": "Claude Sonnet 5",
                "vendor": "anthropic",
                "supports_tools": True,
            },
        ]
        every = [{**m, "mode": "realtime"} for m in realtime] + [
            {**m, "mode": "chat"} for m in chat
        ]
        every.append(
            {
                "model_id": "nomic",
                "title": "Nomic",
                "vendor": "llamacpp",
                "mode": "embedding",
            }
        )
        return [m for m in every if mode in (None, m["mode"])]

    async def calling(db: Any) -> Any:
        if not picked:
            return None
        model_id = picked[-1]
        title, vendor, mode, steers = engines[model_id]
        llm = SimpleNamespace(
            model_id=model_id,
            title=title,
            mode=mode,
            served_by=SimpleNamespace(slug=vendor),
        )
        return SimpleNamespace(llm=llm, steers=list(steers))

    async def use_for_calls(model_id: str) -> str | None:
        if model_id not in engines:
            return f"A live call cannot run on {model_id}."
        picked.append(model_id)
        return None

    async def icons(listed: list[dict[str, Any]]) -> dict[str, str]:
        return {}

    monkeypatch.setattr(models, "catalog", catalog)
    monkeypatch.setattr(live_engines, "calling", calling)
    monkeypatch.setattr(models, "use_for_calls", use_for_calls)
    monkeypatch.setattr(models, "vendor_icons", icons)
    return picked


# What the call setup is in these tests: OpenAI hears.
SETUP = {"stt_provider": "openai_whisper", "stt_model": "gpt-transcribe"}
# What says every voice in these tests: OpenAI.
SPOKEN = {"tts_provider": "openai", "tts_model": "gpt-4o-mini-tts-2025-03-20"}


@pytest.fixture
async def voices(async_db_session: AsyncSession) -> dict[str, VoiceProfile]:
    """Marin (in use, styled) and Nova, both spoken on OpenAI, applied to
    the running settings as the app's startup does."""
    await no_voices(async_db_session)
    setup = CallSetup(**SETUP)
    marin = VoiceProfile(
        name="Marin",
        is_active=True,
        voice="marin",
        tts_speed=1.2,
        extra="Voice Affect: Warm.",
        **SPOKEN,
    )
    nova = VoiceProfile(name="Nova, plain", voice="nova", **SPOKEN)
    async_db_session.add_all([setup, marin, nova])
    await async_db_session.commit()
    await async_db_session.refresh(marin)
    await async_db_session.refresh(nova)
    service = SimpleNamespace(_stt_service=None, _tts_service=None)
    profiles.apply(marin, settings, service, setup)
    return {"marin": marin, "nova": nova}


async def _setup(session: AsyncSession) -> CallSetup:
    setup = await profiles.call_setup(session)
    assert setup is not None
    await session.refresh(setup)
    return setup


async def _unset(*keys: str) -> dict[str, str | None]:
    """``overview.read_keys`` with no key set anywhere."""
    return dict.fromkeys(keys)


def test_profiles_that_failed_to_load_are_a_banner_in_the_dialog(
    hx: TestClient,
    voices: dict[str, VoiceProfile],
    monkeypatch: pytest.MonkeyPatch,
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
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        chip = one(hx.get(f"{VOICES}/chip").text, "button#chat-voice")
        assert text(chip) == "Voice: Marin"
        assert chip.get("hx-get") == VOICES

    def test_with_a_live_engine_it_names_what_calls_run_on(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        calls.append(LIVE)
        chip = one(hx.get(f"{VOICES}/chip").text, "button#chat-voice")
        assert text(chip) == "Calls: Gemini Live"


class TestCalls:
    """What a live call runs on, picked with the voice it speaks in, laid
    out as the parts a call is made of: one model that hears and speaks,
    or hear, think and speak (``chat_calls``)."""

    def test_one_model_lists_the_realtime_models_the_one_in_use_first(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        calls.append("gpt-realtime-2.1")
        html = hx.get(chat_calls.address(VOICES, chat_calls.ONE, chat_calls.ONE)).text

        assert one(html, "[data-calls]").get("data-call-mode") == chat_calls.ONE
        rows = select(html, "[data-call-model]")
        assert [r.get("data-call-model") for r in rows] == ["gpt-realtime-2.1", LIVE]
        current = one(html, "[data-call-model][aria-current=true]")
        assert current.get("data-call-model") == "gpt-realtime-2.1"
        (part,) = select(html, "[data-call-part]")
        assert text(one(part, "[data-name]")) == "GPT Realtime 2.1"
        assert one(html, "[data-call-summary]") is not None

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_the_dialog_shows_the_pick_and_opens_its_list_on_a_click(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        """What calls run on is one card: its list of every model opens
        from it, and closes again from it."""
        calls.append("gpt-realtime-2.1")
        html = hx.get(VOICES).text

        (part,) = select(html, "[data-call-part]")
        assert text(one(part, "[data-name]")) == "GPT Realtime 2.1"
        assert not select(html, "[data-call-model]")
        opens = chat_calls.address(VOICES, chat_calls.ONE, chat_calls.ONE)
        assert part.get("hx-get") == opens
        (opened,) = select(hx.get(opens).text, "[data-call-part]")
        assert opened.get("hx-get") == chat_calls.address(VOICES, chat_calls.ONE)

    @pytest.mark.parametrize(
        ("model", "line"),
        [
            # OpenAI's realtime model takes her voice, style and speed.
            ("gpt-realtime-2.1", "On GPT Realtime 2.1: Marin · her style · 1.2×"),
            # Gemini takes her style; Marin is an OpenAI voice, so Gemini
            # speaks its own, and it has no speed to set.
            (LIVE, "On Gemini Live: its own voice, not Marin's · her style"),
        ],
    )
    def test_speaks_as_says_what_of_her_the_call_takes(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        model: str,
        line: str,
    ) -> None:
        calls.append(model)
        speaks = one(hx.get(VOICES).text, "[data-speaks-as]")

        assert text(one(speaks, "[data-name]")) == "Marin"
        assert text(one(speaks, "[data-speaking]")) == line
        assert one(speaks, "button[data-speak]").get("data-speak") == (
            f"{VOICES}/{voices['marin'].id}/preview"
        )

    @pytest.mark.parametrize(
        ("model", "opened"), [(LIVE, True), ("gpt-realtime-2.1", False)]
    )
    def test_change_opens_unasked_where_the_call_cannot_speak_her(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        model: str,
        opened: bool,
    ) -> None:
        """Marin is an OpenAI voice: on Gemini Live the card offers the
        voices it can speak."""
        calls.append(model)
        html = hx.get(VOICES).text

        assert bool(select(html, "[x-data='{ changing: true }']")) is opened

    def test_speed_is_said_only_where_the_engine_row_steers_it(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The line follows the engine's row, as its session does: an
        OpenAI engine whose row no longer steers speed shows none."""

        steered = live_engines.calling

        async def unsteered(db: Any) -> Any:
            engine = await steered(db)
            return SimpleNamespace(
                llm=engine.llm, steers=[s for s in engine.steers if s != "speed"]
            )

        monkeypatch.setattr(live_engines, "calling", unsteered)
        calls.append("gpt-realtime-2.1")
        speaks = one(hx.get(VOICES).text, "[data-speaks-as]")

        assert "×" not in text(one(speaks, "[data-speaking]"))

    def test_a_chain_shows_what_hears_and_thinks(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        """A chat model that calls tools, local or cloud, runs between the
        setup's STT and the voice's own TTS: each part the setup picks
        named, the models' list below, the summary adding them up. A model
        that does not say it calls tools and one that does not chat are not
        offered. What speaks is the voice's: no part of the setup."""
        calls.append(LOCAL)
        html = hx.get(
            chat_calls.address(VOICES, chat_calls.CHAIN, chat_calls.THINKS)
        ).text

        assert one(html, "[data-calls]").get("data-call-mode") == chat_calls.CHAIN
        parts = {
            p.get("data-call-part"): text(one(p, "[data-name]"))
            for p in select(html, "[data-call-part]")
        }
        assert parts == {
            chat_calls.HEARS: "gpt-transcribe",
            chat_calls.THINKS: "Qwen 3.8 27B",
        }
        opened = one(html, "[data-call-part][aria-current=true]")
        assert opened.get("data-call-part") == chat_calls.THINKS
        rows = [r.get("data-call-model") for r in select(html, "[data-call-model]")]
        assert rows == [LOCAL, CLOUD]
        assert chat_calls.LOCAL["label"] in text(
            one(html, f'[data-call-model="{LOCAL}"]')
        )
        assert chat_calls.CLOUD["label"] in text(
            one(html, f'[data-call-model="{CLOUD}"]')
        )
        assert "in the cloud" in text(one(html, "[data-call-summary]"))
        none(html, "[data-speaks-as] [data-speaking]")

    @pytest.mark.parametrize(
        ("query", "listed"), [("claude", [CLOUD]), ("nothing like it", [])]
    )
    def test_a_list_is_searched_in_its_own_box(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        query: str,
        listed: list[str],
    ) -> None:
        """Thinks lists every vendor's tool callers: the box narrows it,
        keeping the mode and part it searches, and swaps only the list."""
        calls.append(LOCAL)
        where = {"mode": chat_calls.CHAIN, "slot": chat_calls.THINKS}
        html = hx.get(VOICES, params={**where, "q": query}).text

        box = one(html, "[data-calls] form[hx-select]")
        kept = {
            i.get("name"): i.get("value") for i in select(box, "input[type=hidden]")
        }
        assert kept == where
        assert box.get("hx-select") == "#call-list"
        assert one(box, "input[name=q]").get("value") == query
        rows = select(html, "#call-list [data-call-model]")
        assert [r.get("data-call-model") for r in rows] == listed
        if not listed:
            assert text(one(html, "#call-list")) == chat_calls.NO_MATCH

    def test_switching_to_a_chain_with_nothing_local_picked_asks_for_one(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        calls.append(LIVE)
        html = hx.get(chat_calls.address(VOICES, chat_calls.CHAIN)).text

        thinks = one(html, f'[data-call-part="{chat_calls.THINKS}"]')
        assert text(one(thinks, "[data-name]")) == chat_calls.PICK
        assert not select(html, "[data-call-summary]")
        assert not select(html, "[data-call-model][aria-current=true]")

    @pytest.mark.parametrize("answers", [True, False])
    @pytest.mark.parametrize(
        ("part", "setting", "mark", "served"),
        [
            (
                chat_calls.HEARS,
                "HEARING_BASE_URL",
                "data-hear-model",
                PARAKEET,
            ),
        ],
    )
    def test_a_server_of_yours_is_offered_only_while_it_answers(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
        answers: bool,
        part: str,
        setting: str,
        mark: str,
        served: str,
    ) -> None:
        asked: list[str] = []

        async def answering(url: str) -> bool:
            asked.append(url)
            return answers

        monkeypatch.setattr(settings, setting, "http://server:5092/v1")
        monkeypatch.setattr(speech_server, "answers", answering)
        calls.append(LOCAL)
        html = hx.get(chat_calls.address(VOICES, chat_calls.CHAIN, part)).text

        rows = [r.get(mark) for r in select(html, f"[{mark}]")]
        assert (served in rows) is answers
        assert asked  # asked only for the list on show

    def test_hears_lists_the_hearing_models_the_voices_marked(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # The marked model is OpenAI's, listed only with its key.
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        calls.append(LOCAL)
        url = chat_calls.address(VOICES, chat_calls.CHAIN, chat_calls.HEARS)
        listed = hx.get(url).text

        heard = one(listed, "[data-hear-model][aria-current=true]")
        assert heard.get("data-hear-model") == "gpt-transcribe"

    @pytest.mark.parametrize("key", ["sk-test", None])
    def test_hears_offers_a_cloud_model_only_with_its_key(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
        key: str | None,
    ) -> None:
        """What can run is the voice overview's rule (``blocked``): with no
        key, a call on OpenAI's hearing fails on its first turn."""
        monkeypatch.setattr(settings, "OPENAI_API_KEY", key)
        calls.append(LOCAL)
        url = chat_calls.address(VOICES, chat_calls.CHAIN, chat_calls.HEARS)

        rows = [
            r.get("data-hear-model")
            for r in select(hx.get(url).text, "[data-hear-model]")
        ]
        assert ("gpt-transcribe" in rows) is bool(key)

    async def test_hears_picks_the_voices_hearing_model(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        async_db_session: AsyncSession,
    ) -> None:
        """The call setup hears with it, by its own provider, at once: a
        call and the replies said in chat both."""
        calls.append(LOCAL)
        response = hx.post(f"{VOICES}/hears", data={"model_id": PARAKEET})

        setup = await _setup(async_db_session)
        assert (setup.stt_model, setup.stt_provider) == (PARAKEET, "hearing_server")
        assert settings.STT_MODEL == PARAKEET
        hears = one(response.text, f'[data-call-part="{chat_calls.HEARS}"]')
        assert text(one(hears, "[data-name]")) == "Parakeet TDT 0.6B v3 (speaches)"
        assert chat_calls.LOCAL["label"] in text(hears)

    async def test_a_pick_sets_what_calls_run_on_and_leaves_the_voice(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        async_db_session: AsyncSession,
    ) -> None:
        before = voices["marin"].model_dump()
        response = hx.post(f"{VOICES}/calls", data={"model_id": "gpt-realtime-2.1"})

        assert calls == ["gpt-realtime-2.1"]
        await async_db_session.refresh(voices["marin"])
        assert voices["marin"].model_dump() == before
        _, siblings = oob(response.text)
        chip = [e for e in siblings if e.get("id") == "chat-voice"]
        assert [text(e) for e in chip] == ["Calls: GPT Realtime 2.1"]
        part = one(response.text, "[data-call-part] [data-name]")
        assert text(part) == "GPT Realtime 2.1"
        assert not select(response.text, "[data-call-model]")

    def test_a_model_billed_by_time_is_priced_by_the_minute(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """As the summary adds a call up: a row billed by the second says
        what a minute costs, not a token price that was never the bill;
        one billed by its tokens keeps them. A dated snapshot is a version
        of its model, not a row of its own."""
        from app.components.web_frontend import chat_models as models

        listed = models.call_models

        async def timed() -> list[dict[str, Any]]:
            return [
                {**m, "per_second": 0.001} if m["model_id"] == LIVE else m
                for m in await listed()
            ]

        monkeypatch.setattr(models, "call_models", timed)
        html = hx.get(VOICES).text

        assert "$0.06 a minute" in text(one(html, f'[data-call-model="{LIVE}"]'))
        openai = text(one(html, '[data-call-model="gpt-realtime-2.1"]'))
        assert "$4 / $16" in openai and "2 versions" in openai
        assert not select(html, '[data-call-model="gpt-realtime-2.1-2026-08-28"]')

    def test_a_refused_pick_says_why(
        self, hx: TestClient, voices: dict[str, VoiceProfile], calls: list[str]
    ) -> None:
        response = hx.post(f"{VOICES}/calls", data={"model_id": "nope"})

        assert calls == [] and "nope" in triggers(response)["toast"]["text"]


class TestTheDialog:
    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_lists_every_voice_and_marks_the_active_one(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        manage = one(hx.get(VOICES).text, "[data-manage-voices]")
        assert manage.get("hx-get") == f"{VOICES}/manage"
        html = hx.get(f"{VOICES}/manage").text
        none(html, "html")
        rows = select(html, "[data-voice-profile]")
        assert [text(r.cssselect("[data-name]")[0]) for r in rows] == [
            "Marin",
            "Nova, plain",
        ]
        active = one(html, "[data-voice-profile][aria-current=true]")
        assert active.get("data-voice-profile") == str(voices["marin"].id)

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_a_step_deep_goes_back_only_by_back(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        """A click off or Escape holds a screen with its Back (app.js
        ``held``), so a list or form open there is not lost by mistake;
        the dialog's own first screen still closes either way."""
        none(hx.get(VOICES).text, "[data-dialog-back]")
        back = one(hx.get(f"{VOICES}/manage").text, "[data-dialog-back]")
        assert back.get("hx-get") == VOICES

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_a_preview_shows_what_it_is_doing(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        """The same state visuals as the mic (one macro): loading, then an
        equalizer while it plays. A speaker never records."""
        for html in (
            hx.get(VOICES).text,
            hx.get(f"{VOICES}/manage").text,
            hx.get(f"{VOICES}/{voices['marin'].id}/edit").text,
        ):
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
        html = hx.get(f"{VOICES}/manage").text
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
        voices: dict[str, VoiceProfile],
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

    def test_a_realtime_call_marks_a_voice_on_another_vendor(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Calls run on Gemini Live: Nova, an OpenAI voice, cannot be heard
        on one, so Change says why and does not pick her."""
        calls.append(LIVE)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        listed = one(hx.get(f"{VOICES}/speakers").text, "[data-voice-list]")
        nova = one(listed, f'[data-voice-profile="{voices["nova"].id}"]')

        assert one(nova, "[data-voice-state]").get("data-voice-state") == (
            call_setup.NOT_ON_CALLS
        )
        none(nova, "[data-voice-pick]")

    async def test_a_realtime_call_refuses_a_voice_on_another_vendor(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        calls: list[str],
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls.append(LIVE)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
        response = hx.post(f"{VOICES}/{voices['nova'].id}/active")

        assert triggers(response)["toast"]["text"] == "Gemini Live speaks Gemini voices"
        active = await profiles.active_profile(async_db_session)
        assert active is not None and active.name == "Marin"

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
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        monkeypatch: pytest.MonkeyPatch,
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

    def test_a_missing_voice_is_a_404(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        assert hx.post(f"{VOICES}/999999/active").status_code == 404


class TestMaking:
    async def test_a_new_voice_starts_from_the_active_one(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
    ) -> None:
        response = hx.post(VOICES, data={"name": "Marin, faster"})

        assert response.status_code == 200
        made = next(
            p
            for p in await profiles.list_profiles(async_db_session)
            if p.name == "Marin, faster"
        )
        assert (made.voice, made.tts_speed, made.is_active) == (
            "marin",
            1.2,
            False,
        )
        # It opens straight into its own edit form.
        assert (
            one(response.text, "form[data-voice-form]").get("hx-post")
            == f"{VOICES}/{made.id}"
        )

    def test_a_taken_name_is_a_422_with_the_reason(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        response = hx.post(VOICES, data={"name": "Marin"})
        assert response.status_code == 422
        one(response.text, "[role=alert]")


class TestEditing:
    def test_the_form_names_her_voice_and_opens_the_designer(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        """How she sounds (her one voice, what says it, speed, delivery) is
        put together in the voice designer, one place; the form names it
        and opens the designer on this profile. How a call behaves is the
        call setup's, not here."""
        form = one(
            hx.get(f"{VOICES}/{voices['marin'].id}/edit").text, "form[data-voice-form]"
        )
        for column in ("stt_model", "reply", "working_sound", "live_engine"):
            assert not form.cssselect(f"[name={column}]"), column
        said = text(one(form, "[data-speaks-line]"))
        assert said.startswith(f"{voice_name('marin')} · ")
        none(form, "[data-engine]")
        design = one(form, "a[data-voice-design]")
        assert (
            design.get("href")
            == f"/overseer/services/ai/voice?profile={voices['marin'].id}"
        )

    def test_the_form_never_picks_and_claims_no_state_it_did_not_ask(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        """A pick inside the form would drop its unsaved edits; and Ready
        is only said once its engine was asked (Change's list), as Manage's
        rows are not."""
        nova = voices["nova"].id
        form = one(hx.get(f"{VOICES}/{nova}/edit").text, "form[data-voice-form]")
        manage = one(hx.get(f"{VOICES}/manage").text, f'[data-voice-profile="{nova}"]')

        ready = f'[data-voice-state="{call_setup.READY}"]'
        none(form, "[data-voice-pick]")
        none(form, ready)
        none(manage, ready)

    async def test_renaming_keeps_how_she_sounds(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
    ) -> None:
        marin = voices["marin"]
        response = hx.post(f"{VOICES}/{marin.id}", data={"name": "Marin, warm"})

        assert response.status_code == 200
        await async_db_session.refresh(marin)
        assert (marin.name, marin.voice) == ("Marin, warm", "marin")

    def test_a_voice_needs_a_name(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        response = hx.post(f"{VOICES}/{voices['marin'].id}", data={"name": " "})
        assert response.status_code == 422
        one(response.text, "form[data-voice-form] [role=alert]")


class TestCallSettings:
    """How every call behaves, whichever voice speaks: the call setup's
    form, opened from the dialog."""

    def test_the_dialog_opens_it(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        link = one(hx.get(VOICES).text, "[data-call-settings]")
        assert link.get("hx-get") == f"{VOICES}/setup"
        form = one(hx.get(f"{VOICES}/setup").text, "form[data-setup-form]")
        for column in ("stt_model", "reply", "working_sound"):
            one(form, f"select[name={column}]")
        assert [
            i.get("value") for i in form.cssselect("input[name=live_idle_seconds]")
        ] == ["30"]

    # Each step reads the call setup once (as each request does); the
    # test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    async def test_saving_applies_it(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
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
        assert (await _setup(async_db_session)).stt_model == "whisper-1"
        assert settings.TTS_VOICE == "marin"  # the voice untouched

    # Each step reads the call setup once (as each request does); the
    # test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    async def test_a_hearing_model_brings_its_provider(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
    ) -> None:
        """Any hearing model can be picked, and it is heard by its own
        provider: an OpenAI model kept beside Parakeet would be asked of
        the hearing server."""
        hx.post(f"{VOICES}/setup", data=_setup_form(stt_model=PARAKEET))

        assert (await _setup(async_db_session)).stt_provider == "hearing_server"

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
        self, hx: TestClient, voices: dict[str, VoiceProfile], change: dict[str, str]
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


# Each test saves, then reads the list back as the next turn does, so the
# same reads repeat by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestPronunciation:
    """How terms are said, edited beside the voices: a row saved here is
    said its way on the next turn, by every voice, with no restart."""

    SAID = f"{VOICES}/pronunciation"

    def _said(self, html: str) -> dict[str, str]:
        rows = select(html, "#voice-pronunciation tbody tr")
        return {text(row[0]): text(row[1]) for row in rows}

    def test_the_dialog_opens_on_the_list(
        self, hx: TestClient, voices: dict[str, VoiceProfile]
    ) -> None:
        opener = one(hx.get(f"{VOICES}/manage").text, "[data-pronunciations]")
        assert opener.get("hx-get") == self.SAID
        assert self._said(hx.get(self.SAID).text)["Traefik"] == "traffic"

    async def test_a_saved_term_is_said_its_way_from_the_next_turn(
        self, hx: TestClient, async_db_session: AsyncSession
    ) -> None:
        response = hx.post(self.SAID, data={"term": "Illiana", "say": "ill-ee-ah-na"})

        assert response.status_code == 200
        assert self._said(response.text)["Illiana"] == "ill-ee-ah-na"
        assert spoken.pronounced("Hi Illiana") == "Hi ill-ee-ah-na"
        rows = await queries.pronunciations(async_db_session)
        assert ("Illiana", "ill-ee-ah-na") in [(r.term, r.say) for r in rows]

    async def test_saving_a_listed_term_again_changes_how_it_is_said(
        self, hx: TestClient, async_db_session: AsyncSession
    ) -> None:
        hx.post(self.SAID, data={"term": "redis", "say": "ree-dis"})
        hx.post(self.SAID, data={"term": "Redis", "say": "red-dis"})

        assert spoken.pronounced("Redis") == "red-dis"
        rows = await queries.pronunciations(async_db_session)
        assert [r.say for r in rows if r.key == "redis"] == ["red-dis"]

    async def test_any_term_can_go_and_is_then_said_as_written(
        self, hx: TestClient, async_db_session: AsyncSession
    ) -> None:
        """A seeded term is a row like any other: removing it leaves the
        word as written, with nothing in code to put it back."""
        listed = hx.get(self.SAID).text
        rows = select(listed, "#voice-pronunciation tbody tr")
        assert len(select(listed, "#voice-pronunciation tbody button[hx-post]")) == len(
            rows
        )

        response = hx.post(f"{self.SAID}/delete", data={"term": "Traefik"})

        assert "Traefik" not in self._said(response.text)
        keys = [r.key for r in await queries.pronunciations(async_db_session)]
        assert "traefik" not in keys
        assert spoken.pronounced("Traefik") == "Traefik"

    async def test_a_new_table_starts_with_the_seeds(
        self, async_db_session: AsyncSession
    ) -> None:
        rows = await queries.pronunciations(async_db_session)

        assert {(r.term, r.say) for r in rows} == {
            (s.term, s.say) for s in spoken.SEEDED
        }

    async def test_loading_says_the_rows_as_edited(
        self, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.remove(async_db_session, "Traefik")
        await pronunciations.save(async_db_session, "Redis", "ree-dis")

        assert spoken.pronounced("Traefik and Redis") == "Traefik and ree-dis"

    def test_a_term_needs_how_it_is_said(self, hx: TestClient) -> None:
        response = hx.post(self.SAID, data={"term": "Illiana", "say": " "})

        assert response.status_code == 422
        assert "Illiana" not in self._said(response.text)

    async def test_the_app_starts_with_the_saved_list(
        self, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.save(async_db_session, "Steward", "stew-ard")
        spoken.use([])

        await profiles.load_active(async_db_session, settings, SimpleNamespace())

        assert spoken.pronounced("Steward") == "stew-ard"

    async def test_a_voice_outside_the_webserver_says_the_saved_list(
        self, async_db_session: AsyncSession
    ) -> None:
        """The meeting bot and the CLI read the voice themselves
        (``active_settings``); the saved list comes with it."""
        await pronunciations.save(async_db_session, "Steward", "stew-ard")
        spoken.use([])

        await profiles.active_settings(async_db_session, settings)

        assert spoken.pronounced("Steward") == "stew-ard"
