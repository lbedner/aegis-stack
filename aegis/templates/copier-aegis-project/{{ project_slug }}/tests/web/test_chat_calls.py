"""What a live call runs on, picked in the chat's voice dialog: one model
that hears and speaks, or one that hears, one that thinks and the voice's
own (``chat_calls``), and what of her voice the call takes. The dialog's
voices are ``test_chat_voices``'."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import chat_calls, chat_surface
from app.core import hearing_server
from app.core.config import settings
from app.services.ai.domains.voice import (
    call_setup,
    live_engines,
    profiles,
)
from app.services.ai.models.voice import VoiceProfile
from tests._speech_server import PARAKEET
from tests._voice_catalog import seed_engines
from tests.web import voice_dialog
from tests.web.dom import none, one, oob, select, text, triggers
from tests.web.voice_dialog import VOICES, call_setup_row

# A realtime model a live call can run on.
LIVE = "gemini-3.8-live"
# A local chat model, which a call runs on as a cascade.
LOCAL = "qwen3.8:27b"
# A cloud chat model that calls tools, which a call runs on as a cascade too.
CLOUD = "claude-sonnet-5"

client, hx = voice_dialog.client, voice_dialog.hx
keep_settings, voices = voice_dialog.keep_settings, voice_dialog.voices
pytestmark = pytest.mark.usefixtures("voices")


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


def _hearing(html: str) -> list[str | None]:
    """The hearing models offered."""
    return [r.get("data-hear-model") for r in select(html, "[data-hear-model]")]


@pytest.mark.skipif(chat_surface.HAS_CALLS, reason="this install holds calls")
class TestNoCalls:
    """A project that ships no calls (LangChain) but has engine rows, as an
    older one does: none is offered, nor held against a voice."""

    @pytest.fixture(autouse=True)
    async def engines(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await seed_engines(async_db_session)
        monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")

    def test_the_dialog_offers_the_voices_alone(self, hx: TestClient) -> None:
        html = hx.get(VOICES).text
        none(html, "[data-calls]")
        assert "next call" not in html
        assert hx.post(f"{VOICES}/calls", data={}).status_code == 404

    @pytest.mark.queryspy(threshold=3)  # the request, then its check: 2 by design
    async def test_any_voice_can_be_switched_to(
        self,
        hx: TestClient,
        voices: dict[str, VoiceProfile],
        async_db_session: AsyncSession,
    ) -> None:
        """Nova, an OpenAI voice, with Gemini Live the default engine."""
        response = hx.post(f"{VOICES}/{voices['nova'].id}/active")

        assert triggers(response)["toast"]["tone"] != "error"
        active = await profiles.active_profile(async_db_session)
        assert active is not None and active.id == voices["nova"].id


@pytest.mark.skipif(not chat_surface.HAS_CALLS, reason="this install holds no calls")
class TestCalls:
    """What a live call runs on, picked with the voice it speaks in, laid
    out as the parts a call is made of: one model that hears and speaks,
    or hear, think and speak (``chat_calls``)."""

    def test_one_model_lists_the_realtime_models_the_one_in_use_first(
        self, hx: TestClient, calls: list[str]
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
        one(html, "[data-call-summary]")

    # Two requests (the dialog, then what it opens), each reading once:
    # the test takes 2 on purpose, so 3 would be one read too many.
    @pytest.mark.queryspy(threshold=3)
    def test_the_dialog_shows_the_pick_and_opens_its_list_on_a_click(
        self, hx: TestClient, calls: list[str]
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
        self, hx: TestClient, calls: list[str], monkeypatch: pytest.MonkeyPatch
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
        self, hx: TestClient, calls: list[str]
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
        self, hx: TestClient, calls: list[str], query: str, listed: list[str]
    ) -> None:
        """Thinks lists every vendor's tool callers: the box narrows it,
        keeping the mode and part it searches, and swaps only the list."""
        calls.append(LOCAL)
        where = {"mode": chat_calls.CHAIN, "slot": chat_calls.THINKS}
        html = hx.get(VOICES, params={**where, "q": query}).text

        box = one(html, "[data-calls] form[hx-select='#call-list']")
        kept = {
            i.get("name"): i.get("value") for i in select(box, "input[type=hidden]")
        }
        assert kept == where
        assert one(box, "input[name=q]").get("value") == query
        rows = select(html, "#call-list [data-call-model]")
        assert [r.get("data-call-model") for r in rows] == listed
        if not listed:
            assert text(one(html, "#call-list")) == chat_calls.NO_MATCH

    def test_switching_to_a_chain_with_nothing_local_picked_asks_for_one(
        self, hx: TestClient, calls: list[str]
    ) -> None:
        calls.append(LIVE)
        html = hx.get(chat_calls.address(VOICES, chat_calls.CHAIN)).text

        thinks = one(html, f'[data-call-part="{chat_calls.THINKS}"]')
        assert text(one(thinks, "[data-name]")) == chat_calls.PICK
        assert not select(html, "[data-call-summary]")
        assert not select(html, "[data-call-model][aria-current=true]")

    @pytest.mark.parametrize(
        ("reading", "offered"),
        [
            (dict(available=True, models=[PARAKEET]), True),
            (dict(available=True, models=[]), False),
            (dict(available=False, error="ConnectError('refused')"), False),
        ],
    )
    def test_a_server_of_yours_is_offered_only_while_it_answers(
        self,
        hx: TestClient,
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
        reading: dict[str, Any],
        offered: bool,
    ) -> None:
        asked: list[str] = []

        async def reading_server(url: str) -> hearing_server.HearingServerReading:
            asked.append(url)
            return hearing_server.HearingServerReading(base_url=url, **reading)

        monkeypatch.setattr(settings, "HEARING_BASE_URL", "http://server:5092/v1")
        monkeypatch.setattr(hearing_server, "read", reading_server)
        calls.append(LOCAL)
        url = chat_calls.address(VOICES, chat_calls.CHAIN, chat_calls.HEARS)

        assert (PARAKEET in _hearing(hx.get(url).text)) is offered
        assert asked  # asked only for the list on show

    @pytest.mark.parametrize("key", ["sk-test", None])
    def test_hears_offers_a_cloud_model_only_with_its_key(
        self,
        hx: TestClient,
        calls: list[str],
        monkeypatch: pytest.MonkeyPatch,
        key: str | None,
    ) -> None:
        """What can run is the voice overview's rule (``blocked``): with no
        key, a call on OpenAI's hearing fails on its first turn. The one in
        use is marked."""
        monkeypatch.setattr(settings, "OPENAI_API_KEY", key)
        calls.append(LOCAL)
        url = chat_calls.address(VOICES, chat_calls.CHAIN, chat_calls.HEARS)
        listed = hx.get(url).text

        assert ("gpt-transcribe" in _hearing(listed)) is bool(key)
        marked = "[data-hear-model=gpt-transcribe][aria-current=true]"
        assert len(select(listed, marked)) == bool(key)

    @pytest.mark.queryspy(threshold=3)  # the request, then its check: 2 by design
    async def test_hears_picks_the_voices_hearing_model(
        self, hx: TestClient, calls: list[str], async_db_session: AsyncSession
    ) -> None:
        """The call setup hears with it, by its own provider, at once: a
        call and the replies said in chat both."""
        calls.append(LOCAL)
        response = hx.post(f"{VOICES}/hears", data={"model_id": PARAKEET})

        setup = await call_setup_row(async_db_session)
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
        self, hx: TestClient, calls: list[str], monkeypatch: pytest.MonkeyPatch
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

    def test_a_refused_pick_says_why(self, hx: TestClient, calls: list[str]) -> None:
        response = hx.post(f"{VOICES}/calls", data={"model_id": "nope"})

        assert calls == [] and "nope" in triggers(response)["toast"]["text"]

    def test_with_a_live_engine_it_names_what_calls_run_on(
        self, hx: TestClient, calls: list[str]
    ) -> None:
        calls.append(LIVE)
        chip = one(hx.get(f"{VOICES}/chip").text, "button#chat-voice")
        assert text(chip) == "Calls: Gemini Live"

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

    @pytest.mark.queryspy(threshold=3)  # the request, then its check: 2 by design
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
