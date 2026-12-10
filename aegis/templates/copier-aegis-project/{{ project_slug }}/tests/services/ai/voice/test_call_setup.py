"""What a live call is made of, as the voice dialog shows it
(``call_setup``): what hears the caller (the call setup's model) and who
speaks the answer (a voice, on its own engine and model), where each runs,
whether a voice can be heard now, and what the call costs a minute, every
part added up."""

from types import SimpleNamespace
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings as app_settings
from app.services.ai.domains.spend import recording as usage_recording
from app.services.ai.domains.voice import call_setup, overview
from app.services.ai.domains.voice.catalog import get_tts_model, voice_name
from app.services.ai.models.voice import VoiceProfile
from tests._realtime import ENGINE
from tests._session import opens
from tests._speech_server import PARAKEET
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
