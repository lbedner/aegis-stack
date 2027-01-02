"""What a live call is made of, as the voice dialog shows it
(``call_setup``): what hears the caller (the call setup's model) and who
speaks the answer (a voice, on its own engine and model), where each runs,
whether a voice can be heard now, and what the call costs a minute, every
part added up."""

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import hearing_server, speech_server
from app.core.config import settings as app_settings
from app.services.ai.domains.spend import recording as usage_recording
from app.services.ai.domains.voice import call_setup, overview
from app.services.ai.domains.voice.catalog import (
    get_stt_providers,
    get_tts_model,
    get_tts_providers,
    voice_name,
)
from app.services.ai.models.voice import VoiceProfile
from tests._fake_dns import web_answers
from tests._realtime import ENGINE
from tests._session import opens
from tests._speech_server import (
    HALFWAY,
    HALFWAY_SAID,
    PARAKEET,
    SPEACHES,
    serving,
)
from tests._voice_catalog import seed_voice_catalog


def _setup(**columns: Any) -> Any:
    """The running settings on a call setup: cloud hearing and speech
    unless ``columns`` say otherwise."""
    return app_settings.model_copy(
        update={
            "STT_PROVIDER": "openai_whisper",
            "STT_MODEL": "gpt-transcribe",
            "TTS_PROVIDER": "openai",
            "TTS_MODEL": "gpt-4o-mini-tts-2025-03-20",
            **columns,
        }
    )


def _local() -> Any:
    return _setup(
        STT_PROVIDER="hearing_server",
        STT_MODEL=PARAKEET,
        TTS_PROVIDER="local_server",
        TTS_MODEL="kokoro",
    )


def _voice(name: str, provider: str, model: str, voice: str) -> Any:
    return VoiceProfile(
        name=name, tts_provider=provider, tts_model=model, voice=voice, tts_speed=1.2
    )


MARIN = _voice("Marin", "openai", "gpt-4o-mini-tts-2025-03-20", "marin")
HEART = _voice("Heart", "local_server", "kokoro", "local_server:af_heart")


@pytest.mark.parametrize(
    ("model", "paced"),
    [("openai:gpt-realtime-2.1", True), ("openai:gpt-live-1", False)],
)
def test_speed_is_said_only_where_the_call_sends_it(model: str, paced: bool) -> None:
    """Both rows steer speed; GPT-Live's session takes none, so its line
    says none (``live_engines.paces``, as the session reads it)."""
    takes = call_setup.speaking(MARIN, model, ["speed"])["takes"]

    assert ("1.2×" in takes) is paced


def test_it_names_what_hears_and_where() -> None:
    assert call_setup.hears(_setup()) == call_setup.Part(
        "gpt-transcribe", local=False, model="gpt-transcribe"
    )
    assert call_setup.hears(_local()).local


def test_a_voice_says_its_voice_its_model_and_where_it_runs() -> None:
    marin, heart = (call_setup.speaker(v, app_settings) for v in (MARIN, HEART))
    model = get_tts_model("gpt-4o-mini-tts-2025-03-20")

    assert model is not None
    assert (marin.line, marin.where) == (
        f"{voice_name('marin')} · {model.name}",
        "OpenAI",
    )
    assert heart.where == "this Mac"
    # Its model is on its way out: it says so, and can still be picked.
    assert (marin.state, marin.note, marin.usable) == (
        call_setup.RETIRING,
        f"retires {model.retires}",
        True,
    )


def test_an_engine_that_cannot_run_is_why_and_not_picked() -> None:
    why = {"local_server": (overview.DOWN, "Kokoro-FastAPI isn't running")}

    said = call_setup.speaker(HEART, app_settings, why=why)

    assert (said.state, said.note, said.usable) == (
        overview.DOWN,
        "Kokoro-FastAPI isn't running",
        False,
    )


def test_a_voice_a_realtime_call_cannot_speak_is_why_and_not_picked() -> None:
    """A call on Gemini Live speaks Gemini's voices: Marin, an OpenAI
    voice, cannot be heard on it (her there is another profile)."""
    said = call_setup.speaker(MARIN, app_settings, why={}, live=ENGINE)

    assert (said.state, said.note, said.usable) == (
        call_setup.NOT_ON_CALLS,
        f"{ENGINE.llm.title} speaks Gemini voices",
        False,
    )


def test_a_chain_call_speaks_any_voice() -> None:
    """A chain reads her aloud on her own engine, whatever it thinks on."""
    chain = SimpleNamespace(llm=SimpleNamespace(mode="chat"))

    assert call_setup.speaker(MARIN, app_settings, why={}, live=chain).usable


@pytest.fixture
async def priced(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usage_recording, "get_async_session", opens(async_db_session))
    await seed_voice_catalog(async_db_session)


@pytest.mark.usefixtures("priced")
class TestTheSummary:
    async def test_all_on_this_machine_is_free(self) -> None:
        said = await call_setup.chain_summary(
            HEART, _local(), thinks_local=True, wait_ms=1400
        )

        assert said == call_setup.Summary(
            "Runs entirely on this machine", True, "free", "about 1.4s to first word"
        )

    async def test_cloud_speech_is_added_up_by_the_minute(self) -> None:
        """Up to a minute heard and a minute said in each minute of call,
        at the catalog's rates: the local model is free, the call is not."""
        nova = _voice("Nova", "openai", "tts-1", "nova")  # tts-1 says it
        said = await call_setup.chain_summary(
            nova, _setup(), thinks_local=True, wait_ms=None
        )

        assert said.where == "Hears and speaks in the cloud"
        assert not said.local
        # gpt-transcribe $0.0045 a minute heard; tts-1 by the character,
        # a minute's worth ($0.0135)
        assert said.cost == "up to $0.02 a minute"
        assert said.wait == "no calls timed yet"

    async def test_a_cloud_part_with_no_rate_leaves_the_cost_unknown(
        self,
    ) -> None:
        """Priced by its tokens only, a minute of it cannot be costed: the
        call is not cheaper for it."""
        said = await call_setup.chain_summary(
            MARIN, _setup(), thinks_local=True, wait_ms=None
        )

        assert said.cost == "price unknown"

    async def test_one_model_is_its_own_rate(self) -> None:
        """A realtime model hears and speaks itself: its call is its rate,
        by the minute where it bills by time, else by its tokens."""
        by_time = await call_setup.one_summary("gpt-live-1", "openai", wait_ms=900)
        by_tokens = await call_setup.one_summary(
            "gpt-realtime-2.1", "openai", wait_ms=None
        )

        assert by_time == call_setup.Summary(
            "Runs in the cloud (OpenAI)",
            False,
            "$0.05 a minute",
            "about 0.9s to first word",
        )
        assert by_tokens.cost == "priced by its tokens"


HEARING_URL = "http://hearing:8010/v1"
SPEECH_URL = "http://speech:8880/v1"


def _provider(providers: list[Any], provider_id: str) -> Any:
    return next(p for p in providers if p.id == provider_id)


def _refused(_: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("Connection refused")


class TestHearingServerAvailability:
    """A hearing server is runnable only when it can hear: one downloading
    its first model or listing no models is held out with why, while one
    that answers without a model list stays runnable as before."""

    @pytest.fixture
    def hearing_provider(self, monkeypatch: pytest.MonkeyPatch) -> Any:
        monkeypatch.setattr(app_settings, "HEARING_BASE_URL", HEARING_URL)
        monkeypatch.setattr(hearing_server, "fetching", dict)
        return _provider(get_stt_providers(), "hearing_server")

    async def test_a_hearing_server_with_models_is_runnable(
        self, hearing_provider: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        serving(monkeypatch, SPEACHES)

        assert await overview.cannot_run([hearing_provider]) == {}
        assert "hearing_server" in await overview.can_run_now([hearing_provider])

    @pytest.mark.parametrize("answers", [{"/v1/models": {"data": []}}, None])
    async def test_one_downloading_its_first_model_names_the_fetch(
        self,
        hearing_provider: Any,
        monkeypatch: pytest.MonkeyPatch,
        answers: dict[str, Any] | None,
    ) -> None:
        monkeypatch.setattr(hearing_server, "fetching", lambda: {PARAKEET: HALFWAY})
        if answers is None:
            web_answers(monkeypatch, _refused)
        else:
            serving(monkeypatch, answers)

        why = await overview.cannot_run([hearing_provider])
        state, reason = why["hearing_server"]

        assert state == overview.DOWN
        assert f"is downloading its model ({HALFWAY_SAID})" in reason
        assert "hearing_server" not in await overview.can_run_now([hearing_provider])

    async def test_one_answering_with_no_models_is_not_runnable(
        self, hearing_provider: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        serving(monkeypatch, {"/v1/models": {"data": []}})

        why = await overview.cannot_run([hearing_provider])
        state, reason = why["hearing_server"]

        assert state == overview.DOWN
        assert "holds no model" in reason.lower()
        assert "hearing_server" not in await overview.can_run_now([hearing_provider])

    @pytest.mark.parametrize(
        "reply",
        [404, b"<html>not json</html>", {"ok": True}],
    )
    async def test_one_that_answers_without_listing_models_stays_runnable(
        self,
        hearing_provider: Any,
        monkeypatch: pytest.MonkeyPatch,
        reply: Any,
    ) -> None:
        serving(monkeypatch, {"/v1/models": reply})

        assert await overview.cannot_run([hearing_provider]) == {}
        assert "hearing_server" in await overview.can_run_now([hearing_provider])

    async def test_one_that_does_not_answer_keeps_its_reason(
        self, hearing_provider: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        web_answers(monkeypatch, _refused)

        why = await overview.cannot_run([hearing_provider])

        assert why == {
            "hearing_server": (overview.DOWN, f"{hearing_provider.name} isn't running")
        }

    async def test_each_server_is_asked_once_together_with_the_others(
        self, hearing_provider: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Hearing uses ``hearing_server.read`` while other served providers
        keep ``speech_server.answers``, each probed once concurrently."""
        monkeypatch.setattr(app_settings, "SPEECH_BASE_URL", SPEECH_URL)
        speech_provider = _provider(get_tts_providers(), "local_server")

        read_urls: list[str] = []
        answered_urls: list[str] = []
        both_started = asyncio.Event()

        async def _meet() -> None:
            if len(read_urls) + len(answered_urls) >= 2:
                both_started.set()
            await asyncio.wait_for(both_started.wait(), timeout=1.0)

        async def fake_read(url: str) -> hearing_server.HearingServerReading:
            read_urls.append(url)
            await _meet()
            return hearing_server.HearingServerReading(
                base_url=url, available=True, models=[PARAKEET]
            )

        async def fake_answers(url: str) -> bool:
            answered_urls.append(url)
            await _meet()
            return True

        monkeypatch.setattr(hearing_server, "read", fake_read)
        monkeypatch.setattr(speech_server, "answers", fake_answers)

        why = await overview.cannot_run([speech_provider, hearing_provider])

        assert why == {}
        assert read_urls == [HEARING_URL]
        assert answered_urls == [SPEECH_URL]
