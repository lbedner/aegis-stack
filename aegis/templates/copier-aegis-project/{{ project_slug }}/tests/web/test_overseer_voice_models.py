"""Overseer's Voice page, its Models tab: one tight table of what the active
profile uses, every model and every voice, each a row the page's filters
narrow (``data-facets``), each voice playing on a model that speaks it, Use
putting one on the active profile. Below it, a line said in a chosen voice
and an audio file transcribed."""

from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import overseer_ai_voice
from app.core.config import settings
from app.services.ai.domains.voice import (
    library,
)
from app.services.ai.domains.voice.tts import server
from app.services.ai.models.voice import VoiceProfile
from tests.web import voice_page
from tests.web.conftest import HX
from tests.web.dom import (
    none,
    one,
    select,
    text,
    triggers,
)
from tests.web.voice_page import PARTIALS, voice_tab

client = voice_page.client
no_library = voice_page.no_library
hers = voice_page.hers
heard = voice_page.heard
pytestmark = pytest.mark.usefixtures("hers")


ROWS = "#ai-voice-rows tr"


def _rows(html: str, kind: str) -> list[Any]:
    return select(html, f'{ROWS}[data-facet-kind="{kind}"]')


def _row(html: str, kind: str, name: str) -> Any:
    # A word of its own: "Kore" is in "Korean" (a Qwen voice's language).
    [found] = [r for r in _rows(html, kind) if name in text(r).split()]
    return found


async def test_what_is_in_use_leads_the_models(client: TestClient) -> None:
    html = voice_tab(client)
    used = _rows(html, "use")

    # Then calls, where a live engine is set up.
    assert [text(r.cssselect("td")[0]) for r in used] == ["Speaking", "Listening"]
    assert "tts-1" in text(used[0]) and "alloy" in text(used[0])
    assert "OPENAI_API_KEY" in text(used[0])  # named, since it is missing


async def test_every_model_and_voice_is_a_row_the_filters_narrow(
    client: TestClient,
) -> None:
    html = voice_tab(client)
    form = one(html, 'form[data-facets="#ai-voice-rows"]')

    for name in ("kind", "provider", "model"):
        assert select(form, f"[data-checklist] input[name={name}]"), name
    one(form, 'input[data-filter="#ai-voice-rows"]')
    kore = _row(html, "voice", "Kore")
    assert kore.get("data-facet-provider") == "gemini"
    assert "gemini-3.8-flash-tts" in kore.get("data-facet-model").split()
    _row(html, "tts", "gemini-3.8-flash-lite-tts")
    _row(html, "stt", "whisper-1")


async def test_the_speech_servers_rows_lead_to_its_own_page(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the inference component tracks the speech server, Inference >
    Speech shows it whole: its rows lead there."""
    pytest.importorskip("app.components.inference.sampler", reason="no inference")
    url = "http://localhost:8880/v1"
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", url)
    monkeypatch.setattr(library, "TRIED", {"gemini", server.SERVER.prefix + url})

    html = voice_tab(client)

    served = select(
        html, f'{ROWS}[data-facet-provider="{server.SERVER.provider.value}"]'
    )
    assert served
    for row in served:
        link = one(row, "a[data-speech-page]")
        assert link.get("href") == overseer_ai_voice.SPEECH_PAGE
    assert not select(_row(html, "voice", "Kore"), "a[data-speech-page]")


@pytest.mark.usefixtures("heard")
async def test_each_voice_plays_on_a_model_that_speaks_it(client: TestClient) -> None:
    """tts-1 is in use, and does not speak marin: its row plays marin on
    one that does, as the preview route picks (``speaking_model``)."""
    html = voice_tab(client)

    plays = {
        name: one(_row(html, "voice", name), "[data-speak]").get("data-speak")
        for name in ("Marin", "Alloy", "Kore")
    }
    on = {
        name: dict(parse_qsl(url.partition("?")[2]))["model"]
        for name, url in plays.items()
    }

    assert all(url.startswith("/api/v1/voice/preview/") for url in plays.values())
    assert (on["Marin"], on["Alloy"]) == ("gpt-realtime-2.1-mini", "tts-1")
    assert on["Kore"].startswith("gemini-")


@pytest.mark.usefixtures("heard")
async def test_only_a_speech_model_that_says_her_voice_is_offered(
    client: TestClient,
) -> None:
    """Hers is alloy: tts-1-hd says it, Gemini's models do not. A Use
    there would be refused (her on Gemini is another profile), so none is
    offered."""
    html = voice_tab(client)

    one(_row(html, "tts", "tts-1-hd"), "[data-voice-use]")
    none(_row(html, "tts", "gemini-3.8-flash-tts"), "[data-voice-use]")


async def test_a_provider_without_its_key_says_so_instead_of_playing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no GOOGLE_API_KEY, a Gemini voice cannot speak: offered, a Use
    would leave the stack with no voice at all. It says what it needs."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    kore = _row(voice_tab(client), "voice", "Kore")

    assert not kore.cssselect("[data-speak], [data-voice-use]")
    assert "GOOGLE_API_KEY missing" in text(kore)


# Each step reads the call setup once (as each request does); the
# test takes 3 on purpose, so 4 would be one read too many.
@pytest.mark.queryspy(threshold=4)
async def test_use_puts_a_voice_on_the_active_profile(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """An OpenAI voice is hers on OpenAI, where she speaks: she moves to a
    model that speaks it (tts-1 does not speak marin), saved and in use at
    once."""
    response = client.post(
        f"{PARTIALS}/voice/use",
        data={"tts_voice": "marin"},
        headers=HX,
    )

    assert response.status_code == 200, response.text
    await async_db_session.refresh(hers)
    assert hers.voice == "marin"
    assert hers.tts_model == "gpt-realtime-2.1-mini"
    assert settings.TTS_VOICE == "marin"
    assert "marin" in text(_rows(voice_tab(client), "use")[0])


async def test_a_voice_for_another_engine_is_hers_there(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """A Gemini voice is hers on Gemini, and she is spoken there: what is
    used is what is heard. One voice: her OpenAI one goes."""
    client.post(
        f"{PARTIALS}/voice/use",
        data={"tts_voice": "Kore"},
        headers=HX,
    )

    await async_db_session.refresh(hers)
    assert hers.voice == "Kore"
    assert (settings.TTS_PROVIDER, settings.TTS_VOICE) == ("gemini", "Kore")


async def test_a_choice_not_in_the_catalog_is_the_toast(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """A row's ``use`` naming nothing the catalog has says so, and the
    profile is left as it was (a 500 before)."""
    before = hers.voice
    response = client.post(
        f"{PARTIALS}/voice/use",
        data={"tts_voice": "no-such-voice"},
        headers=HX,
    )

    assert response.status_code == 200, response.text
    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and "voice catalog" in toast["text"]
    await async_db_session.refresh(hers)
    assert hers.voice == before


async def test_a_line_is_said_in_a_voice_picked_by_provider(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the table, the voices offered to say a line are the ones that
    can be heard here, under their providers, starting on the one in use."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = voice_tab(client)
    picker = one(html, "#ai-voice-try [data-dropdown]")

    groups = [text(h).split(" · ")[0] for h in picker.cssselect("[data-voice-group]")]
    voices = [b.get("data-voice") for b in picker.cssselect("[data-voice]")]
    assert groups == ["OpenAI"]
    assert "alloy" in voices and not {"Kore", "bm_george"} & set(voices)
    assert text(one(picker, "summary")) == "Alloy"
    # Listen sends the voice and the line as its form's fields, nothing else.
    said = one(html, "#ai-voice-try form")
    assert one(said, "[data-speak-form]").get("data-speak").endswith("/preview")
    fields = [i.get("name") for i in said.cssselect("input[name]")]
    assert sorted(fields) == ["text", "voice_id"]


def test_an_upload_is_transcribed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def transcribe(audio: Any) -> Any:
        return SimpleNamespace(text="hello from the file", language="en", duration=1.2)

    monkeypatch.setattr(overseer_ai_voice, "transcribe", transcribe)
    response = client.post(
        f"{PARTIALS}/voice/transcribe",
        files={"audio": ("clip.wav", b"RIFF....", "audio/wav")},
    )
    assert response.status_code == 200, response.text
    assert "hello from the file" in text(one(response.text, "#ai-voice-transcript"))


def test_a_refused_upload_is_the_toast(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def transcribe(audio: Any) -> Any:
        raise HTTPException(status_code=400, detail="Unsupported audio format: txt")

    monkeypatch.setattr(overseer_ai_voice, "transcribe", transcribe)
    response = client.post(
        f"{PARTIALS}/voice/transcribe",
        files={"audio": ("notes.txt", b"hi", "text/plain")},
    )
    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and "Unsupported audio format" in toast["text"]
