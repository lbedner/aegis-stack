"""Overseer's Voice page, its Clips tab: a voice cloned from a few seconds
of audio, made from another voice or uploaded, heard, renamed, reworded and
deleted."""

from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend import overseer_ai_voice
from app.services.ai.domains.voice import (
    clips,
)
from app.services.ai.domains.voice.tts import server
from app.services.ai.domains.voice.tts.realtime import wav
from app.services.ai.models.voice import VoiceProfile
from tests._voice_settings import A_CLIP
from tests.web import voice_page
from tests.web.dom import (
    asked,
    location,
    none,
    one,
    select,
    text,
    triggers,
)
from tests.web.voice_page import PAGE, PARTIALS, editor, voice_tab

client = voice_page.client
no_library = voice_page.no_library
hers = voice_page.hers
pytestmark = pytest.mark.usefixtures("hers")


def _wav() -> bytes:
    """A tenth of a second of silence."""
    return wav(b"\0\0" * 2_400)


async def _clip(db: AsyncSession, name: str, source: str = "") -> Any:
    return await clips.made(db, name, _wav(), "Hello there.", source)


async def _lily(db: AsyncSession) -> Any:
    """A clip made from a voice of the speech server's."""
    return await _clip(db, "Lily", "local_server:bf_lily")


async def _speaks(db: AsyncSession, profile: VoiceProfile, clip: Any) -> None:
    profile.voice = server.clip_voice(clip.id)
    db.add(profile)
    await db.commit()


@pytest.mark.queryspy(allow_n_plus_one=True)  # two editors, one after the other
async def test_any_voice_but_a_clip_can_be_made_a_clip(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = editor(client, hers, voice="mlx_audio:serena")
    clip = editor(client, hers, voice=A_CLIP)

    clone = one(html, "[data-voice-chosen] [data-voice-clone]")
    assert clone.get("hx-post") == f"{PARTIALS}/voice/clips/clone"
    none(clip, "[data-voice-clone]")


async def test_clone_makes_a_clip_and_opens_the_editor_on_it(
    client: TestClient,
    hers: VoiceProfile,
    clip_speech: list[Any],
    async_db_session: AsyncSession,
) -> None:
    """The rest of the editor's choices ride along; the voice's own (its
    model) do not, so Base, the one model that says a clip, is picked."""
    response = client.post(
        f"{PARTIALS}/voice/clips/clone",
        data={
            "profile": str(hers.id),
            "voice": "local_server:bf_lily",
            "model": "kokoro",
            "extra": "Slowly.",
            "go": "model",
        },
    )

    assert response.status_code == 200, response.text
    [made] = await clips.known(async_db_session)
    query = dict(parse_qsl(location(response).partition("?")[2]))
    assert [voice for voice, _, _ in clip_speech] == ["local_server:bf_lily"]
    assert query == {
        "profile": str(hers.id),
        "extra": "Slowly.",
        "voice": server.clip_voice(made.id),
    }


@pytest.mark.queryspy(allow_n_plus_one=True)  # two pages in turn
async def test_the_clips_tab_lists_each_clip_to_hear_and_open(
    client: TestClient,
    hx: TestClient,
    hers: VoiceProfile,
    async_db_session: AsyncSession,
) -> None:
    """A row a clip: where it came from, who speaks it, heard as it is and
    as its clone says it; its name opens it in the drawer."""
    await _clip(async_db_session, "Gran")
    lily = await _lily(async_db_session)
    await _speaks(async_db_session, hers, lily)

    html = voice_tab(client, "clips")
    fragment = hx.get(f"{PAGE}/voice", params={"tab": "clips"}).text

    one(html, "#ai-voice-clips")
    none(fragment, "html")
    assert len(select(html, "[data-clip]")) == 2
    row = one(html, f"#voice-clip-{lily.id}")
    assert hers.name in text(row)
    opened = one(row, "a")
    assert text(opened) == "Lily"
    assert dict(parse_qsl(opened.get("href").split("?")[1])) == {
        "tab": "clips",
        "clip": str(lily.id),
    }
    plays = [b.get("data-speak") for b in select(row, "[data-speak]")]
    assert plays == [
        f"/api/v1/voice/design/clips/{lily.id}/audio",
        f"/api/v1/voice/preview/{server.clip_voice(lily.id)}",
    ]
    none(html, "textarea[name=words]")
    none(html, "form")  # a new one is made in a dialog, not a form left open
    opener = one(html, "#ai-voice-clips [data-clip-new]")
    assert opener.get("hx-get") == f"{overseer_ai_voice.CLIPS_URL}/new"
    sync = one(voice_tab(client, "clips", clip=str(lily.id)), "[data-drawer-sync]")
    assert sync.get("data-drawer-url") == overseer_ai_voice.clip_drawer_url(lily.id)


@pytest.mark.queryspy(allow_n_plus_one=True)  # two drawers in turn
async def test_the_drawer_edits_a_clip_and_only_an_uploaded_ones_words(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    gran = await _clip(async_db_session, "Gran")
    lily = await _lily(async_db_session)

    html = client.get(overseer_ai_voice.clip_drawer_url(lily.id)).text
    uploaded = client.get(overseer_ai_voice.clip_drawer_url(gran.id)).text

    form = one(html, "form[data-clip-edit]")
    assert form.get("hx-post") == f"{PARTIALS}/voice/clips/{lily.id}"
    assert one(form, "input[name=name]").get("value") == "Lily"
    assert one(form, "textarea[name=words]").get("readonly") is not None
    assert one(uploaded, "textarea[name=words]").get("readonly") is None
    title, button = asked(client, one(html, "[data-clip-delete]"))
    assert (title, button.get("hx-delete")) == ("Delete Lily?", form.get("hx-post"))
    assert len(select(html, "[data-speak]")) == 2
    assert client.get(overseer_ai_voice.clip_drawer_url(0)).status_code == 404


@pytest.mark.queryspy(allow_n_plus_one=True)  # two saves in turn
async def test_a_clip_is_renamed_and_an_uploaded_one_reworded(
    client: TestClient, async_db_session: AsyncSession
) -> None:
    gran = await _clip(async_db_session, "Gran")
    lily = await _lily(async_db_session)
    url = f"{PARTIALS}/voice/clips"

    saved = client.post(f"{url}/{lily.id}", data={"name": "Lily B", "words": ""})
    client.post(f"{url}/{gran.id}", data={"name": "Gran", "words": "Hello, dear."})

    assert location(saved).endswith(f"clip={lily.id}")
    kept = {clip.name: clip.words for clip in await clips.known(async_db_session)}
    assert kept == {"Lily B": "Hello there.", "Gran": "Hello, dear."}


async def test_no_clips_is_the_empty_state(client: TestClient) -> None:
    html = voice_tab(client, "clips")

    none(html, "[data-clip]")
    one(html, "#ai-voice-clips [data-empty]")


def test_the_new_clip_dialog_uploads_a_file(client: TestClient) -> None:
    form = one(
        client.get(f"{overseer_ai_voice.CLIPS_URL}/new").text, "form[data-clip-upload]"
    )

    assert form.get("hx-post") == overseer_ai_voice.CLIPS_URL
    assert form.get("hx-encoding") == "multipart/form-data"
    one(form, "input[name=name]")
    one(form, "input[type=file][name=audio]")


async def test_a_file_uploaded_is_a_clip_its_words_transcribed(
    client: TestClient, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def transcribe(audio: Any) -> Any:
        return SimpleNamespace(text="Hello from the file.")

    monkeypatch.setattr(overseer_ai_voice, "transcribe", transcribe)
    response = client.post(
        f"{PARTIALS}/voice/clips",
        data={"name": "Gran"},
        files={"audio": ("gran.wav", _wav(), "audio/wav")},
    )

    assert response.status_code == 200, response.text
    [made] = await clips.known(async_db_session)
    assert (made.name, made.words) == ("Gran", "Hello from the file.")
    # The dialog shut, the clip open in the drawer, its words to check.
    assert location(response).endswith(f"clip={made.id}")
    assert "dialog:close" in triggers(response)


async def test_a_clip_a_profile_speaks_is_not_deleted(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    lily = await _lily(async_db_session)
    await _speaks(async_db_session, hers, lily)

    response = client.delete(f"{PARTIALS}/voice/clips/{lily.id}")

    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and hers.name in toast["text"]
