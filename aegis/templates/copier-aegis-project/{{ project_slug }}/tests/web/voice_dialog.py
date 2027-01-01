"""The chat's voice dialog, for its tests: signed in to the Overseer's
mount on the test's own session, two voices kept and the call setup they
are spoken with. A test file takes the fixtures it uses by name
(``client = voice_dialog.client``)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend.overseer_ai_chat import OVERSEER
from app.components.web_frontend.routes.partials import chat_voices
from app.core.config import settings
from app.services.ai.domains.voice import (
    profiles,
)
from app.services.ai.models.voice import CallSetup, VoiceProfile
from tests._session import opens
from tests._voice_catalog import keep_voice_settings, no_voices
from tests._voice_settings import speaking
from tests.web.conftest import HX
from tests.web.overseer import AI, on_session, sign_in, status_with

VOICES = f"{OVERSEER.path}/voices"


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
    client.headers.update(HX)
    return client


@pytest.fixture(autouse=True)
def keep_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switching a profile writes the running settings; each test puts
    them back."""
    keep_voice_settings(monkeypatch)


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
    profiles.apply(marin, settings, speaking(), setup)
    return {"marin": marin, "nova": nova}


async def call_setup_row(session: AsyncSession) -> CallSetup:
    setup = await profiles.call_setup(session)
    assert setup is not None
    await session.refresh(setup)
    return setup
