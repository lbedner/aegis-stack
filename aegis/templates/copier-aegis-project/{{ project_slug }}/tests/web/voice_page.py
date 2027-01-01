"""The Overseer AI page's Voice section, for its tests: signed in on the
test's own session with one voice, hers, in use. A test file takes the
fixtures it uses by name (``client = voice_page.client``)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.config import settings
from app.services.ai.domains.voice import library
from app.services.ai.models.voice import VoiceProfile
from tests._voice_catalog import keep_voice_settings, only_profile
from tests.web.overseer import AI, on_session, sign_in, status_with

PAGE = "/overseer/services/ai"
PARTIALS = "/partials/overseer/ai"


@pytest.fixture
def client(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession
) -> TestClient:
    on_session(app, async_db_session)
    keep_voice_settings(monkeypatch)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    sign_in(app, monkeypatch, status_with(services=[AI]))
    return TestClient(app)


@pytest.fixture(autouse=True)
def no_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gemini's voice library is asked over the network: never here."""
    monkeypatch.setattr(library, "TRIED", {"gemini"})
    monkeypatch.setattr(library, "KEPT", {})


@pytest.fixture
async def hers(async_db_session: AsyncSession) -> VoiceProfile:
    return await only_profile(async_db_session)


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both speech servers you run set up, at addresses of their own."""
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", "http://server:8880/v1")
    monkeypatch.setattr(settings, "MLX_AUDIO_BASE_URL", "http://server:8881/v1")


@pytest.fixture
def heard(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Both providers' voices can be heard (``client`` starts with no key)."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "set")


def voice_tab(client: TestClient, tab: str = "models", **query: str) -> str:
    """The Voice section's tab: Models (its table) unless asked for Profiles."""
    params = query | ({} if tab == "profiles" else {"tab": tab})
    response = client.get(f"{PAGE}/voice", params=params)
    assert response.status_code == 200, response.text
    return response.text


def editor(client: TestClient, profile: VoiceProfile, **query: str) -> str:
    return voice_tab(client, "profiles", profile=str(profile.id), **query)


async def speaks_marin(session: AsyncSession, hers: VoiceProfile) -> None:
    """Hers is marin, on a model that speaks her."""
    hers.voice, hers.tts_model = "marin", "gpt-realtime-2.1-mini"
    session.add(hers)
    await session.commit()
