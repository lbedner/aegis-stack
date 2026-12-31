"""Overseer's Voice page, its voice profiles: listed with what each speaks
on, made, copied, renamed, deleted and put in use; and how terms are said,
whoever says them."""

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend.overseer_ai_common import section_url
from app.core.config import settings
from app.services.ai.domains.voice import (
    overview,
    profiles,
    pronunciations,
    queries,
    spoken,
)
from app.services.ai.models.voice import VoiceProfile
from tests.web import voice_page
from tests.web.conftest import HX
from tests.web.dom import (
    asked,
    location,
    none,
    one,
    select,
    text,
    triggers,
)
from tests.web.voice_page import PARTIALS, editor, voice_tab

client = voice_page.client
no_library = voice_page.no_library
hers = voice_page.hers
pytestmark = pytest.mark.usefixtures("hers")


# The tab twice in turn, the banner on and then off: its reads repeat.
@pytest.mark.queryspy(allow_n_plus_one=True)
@pytest.mark.parametrize("tab", ["profiles", "clips", "models"])
async def test_profiles_that_failed_to_load_are_a_banner_on_every_tab(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tab: str
) -> None:
    monkeypatch.setattr(profiles, "unloaded", [profiles.UNLOADED])
    assert (
        text(one(voice_tab(client, tab), "[data-voice-unloaded]")) == profiles.UNLOADED
    )
    monkeypatch.setattr(profiles, "unloaded", [])
    none(voice_tab(client, tab), "[data-voice-unloaded]")


async def test_every_profile_is_shown_as_speaks_as_shows_it(
    client: TestClient,
    hers: VoiceProfile,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hers in use; Nova can be heard, so it is put in use from its row;
    Kokoro's server has no address here, so its row says why instead."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", None)
    nova = VoiceProfile(name="Nova", tts_provider="openai", voice="nova")
    heart = VoiceProfile(
        name="Heart", tts_provider="local_server", voice="local_server:af_heart"
    )
    async_db_session.add_all([nova, heart])
    await async_db_session.commit()
    html = voice_tab(client, "profiles")

    mine = one(html, f"#voice-profile-{hers.id}")
    assert text(one(mine, "[data-kind]")) == "OpenAI"
    assert one(mine, "[data-voice-state]").get("data-voice-state") == "In use"
    menu = one(mine, "[data-dropdown]")
    assert one(menu, "[data-voice-edit]").get("href").endswith(f"?profile={hers.id}")
    one(mine, "[data-speak]")
    duplicate = one(menu, "[data-voice-duplicate]")
    assert duplicate.get("hx-post") == f"{PARTIALS}/voice/profiles/{hers.id}/duplicate"
    # A refusal is a toast with no body; swapped in, it would blank the item.
    assert duplicate.get("hx-swap") == "none"
    none(mine, "[data-voice-delete]")
    novas = one(html, f"#voice-profile-{nova.id}")
    one(novas, "[data-use-profile]")
    assert one(novas, "[data-dropdown] [data-voice-delete]").get("hx-get") == (
        f"{PARTIALS}/voice/profiles/{nova.id}/confirm-delete"
    )
    kokoro = one(html, f"#voice-profile-{heart.id}")
    none(kokoro, "[data-use-profile]")
    assert text(one(kokoro, "[data-kind]")) == "Kokoro"
    assert one(kokoro, "[data-voice-state]").get("data-voice-state") == (
        overview.MAC_ONLY
    )


async def test_another_profile_is_made_the_one_in_use(
    client: TestClient, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    plain = VoiceProfile(name="Plain", tts_provider="openai", voice="nova")
    async_db_session.add(plain)
    await async_db_session.commit()

    client.post(f"{PARTIALS}/voice/profile", data={"profile_id": plain.id})

    assert settings.TTS_VOICE == "nova"


async def test_one_that_cannot_be_heard_is_refused_with_why(
    client: TestClient, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its engine's key missing: a call on it would be silent."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    plain = VoiceProfile(name="Plain", tts_provider="openai", voice="nova")
    async_db_session.add(plain)
    await async_db_session.commit()

    response = client.post(
        f"{PARTIALS}/voice/profile",
        data={"profile_id": plain.id},
        headers=HX,
    )

    assert "OPENAI_API_KEY missing" in triggers(response)["toast"]["text"]


@pytest.mark.queryspy(allow_n_plus_one=True)  # the page, then its dialog posts
async def test_a_new_profile_starts_blank_at_its_voice(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    hers.extra = "Slowly."
    async_db_session.add(hers)
    await async_db_session.commit()
    page = voice_tab(client, "profiles")
    none(page, "#ai-voice-profiles form")  # made in a dialog, not a form left open
    opener = one(page, "#ai-voice-profiles [data-profile-new]")
    form = one(client.get(opener.get("hx-get")).text, "form[data-profile-new-form]")
    one(form, "input[name=name][required]")

    response = client.post(form.get("hx-post"), data={"name": "Calls"})

    assert response.status_code == 200, response.text
    [made] = [
        p for p in await profiles.list_profiles(async_db_session) if p.name == "Calls"
    ]
    assert made.extra is None


@pytest.mark.queryspy(allow_n_plus_one=True)  # the request, then the test reads back
async def test_duplicate_copies_a_profile_and_opens_it(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    response = client.post(
        f"{PARTIALS}/voice/profiles/{hers.id}/duplicate",
        headers=HX,
    )

    assert response.status_code == 200, response.text
    [copied] = [
        p
        for p in await profiles.list_profiles(async_db_session)
        if p.name == "Hers copy"
    ]
    assert copied.voice == hers.voice and not copied.is_active


# Each test posts, then reads back what it changed: the reads repeat.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestRenamingAndDeleting:
    """A profile is renamed and deleted where it is designed, its editor;
    the one in use is never deleted: something must always speak."""

    async def test_renaming_keeps_how_she_sounds(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        form = one(editor(client, hers), "form[data-voice-rename]")
        assert form.get("hx-post") == f"{PARTIALS}/voice/profiles/{hers.id}/rename"

        response = client.post(form.get("hx-post"), data={"name": "Hers, warm"})

        assert location(response) == section_url("voice", profile=str(hers.id))
        await async_db_session.refresh(hers)
        assert (hers.name, hers.voice) == ("Hers, warm", "alloy")

    async def test_a_name_left_blank_is_refused(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        url = f"{PARTIALS}/voice/profiles/{hers.id}/rename"
        toast = triggers(client.post(url, data={"name": " "}))["toast"]

        assert (toast["tone"], toast["text"]) == ("error", profiles.NEEDS_NAME)
        await async_db_session.refresh(hers)
        assert hers.name == "Hers"

    async def test_one_not_in_use_is_deleted_back_to_the_list(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        nova = await profiles.create(async_db_session, name='Nova "warm"', like=hers)
        title, button = asked(client, one(editor(client, nova), "[data-voice-delete]"))
        url = button.get("hx-delete")
        assert title == 'Delete Nova "warm"?'
        assert url == f"{PARTIALS}/voice/profiles/{nova.id}"

        response = client.delete(url)

        assert location(response) == section_url("voice")
        assert "dialog:close" in triggers(response)
        names = [p.name for p in await profiles.list_profiles(async_db_session)]
        assert names == ["Hers"]

    async def test_the_one_in_use_offers_no_delete_and_refuses_one(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        none(editor(client, hers), "[data-voice-delete]")

        url = f"{PARTIALS}/voice/profiles/{hers.id}"
        toast = triggers(client.delete(url))["toast"]

        assert toast["tone"] == "error" and "in use" in toast["text"]
        assert await profiles.active_profile(async_db_session) is not None


# Each test saves, then reads the list back as the next turn does, so the
# same reads repeat by construction.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestPronunciation:
    """How terms are said, a tab of the Voice page: a row saved here is
    said its way on the next turn, by every voice, with no restart."""

    SAID = f"{PARTIALS}/voice/pronunciation"

    def _said(self, html: str) -> dict[str, str]:
        rows = select(html, "#voice-pronunciation tbody tr")
        return {text(row[0]): text(row[1]) for row in rows}

    async def test_the_tab_lists_every_term(
        self, client: TestClient, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.save(async_db_session, "Traefik", "traffic")

        html = voice_tab(client, "pronunciation")

        assert self._said(html)["Traefik"] == "traffic"
        form = one(html, "#voice-pronunciation form")
        assert form.get("hx-post") == self.SAID
        assert form.get("hx-target") == "#voice-pronunciation"

    async def test_a_saved_term_is_said_its_way_from_the_next_turn(
        self, client: TestClient, async_db_session: AsyncSession
    ) -> None:
        response = client.post(
            self.SAID, data={"term": "Illiana", "say": "ill-ee-ah-na"}
        )

        assert response.status_code == 200
        assert self._said(response.text)["Illiana"] == "ill-ee-ah-na"
        assert spoken.pronounced("Hi Illiana") == "Hi ill-ee-ah-na"
        rows = await queries.pronunciations(async_db_session)
        assert ("Illiana", "ill-ee-ah-na") in [(r.term, r.say) for r in rows]

    async def test_saving_a_listed_term_again_changes_how_it_is_said(
        self, client: TestClient, async_db_session: AsyncSession
    ) -> None:
        client.post(self.SAID, data={"term": "redis", "say": "ree-dis"})
        client.post(self.SAID, data={"term": "Redis", "say": "red-dis"})

        assert spoken.pronounced("Redis") == "red-dis"
        rows = await queries.pronunciations(async_db_session)
        assert [r.say for r in rows if r.key == "redis"] == ["red-dis"]

    async def test_any_term_can_go_and_is_then_said_as_written(
        self, client: TestClient, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.save(async_db_session, "Traefik", "traffic")
        listed = voice_tab(client, "pronunciation")
        [remove] = [
            row.cssselect("button[hx-post]")[0]
            for row in select(listed, "#voice-pronunciation tbody tr")
            if text(row[0]) == "Traefik"
        ]

        response = client.post(remove.get("hx-post"), data={"term": "Traefik"})

        assert "Traefik" not in self._said(response.text)
        keys = [r.key for r in await queries.pronunciations(async_db_session)]
        assert "traefik" not in keys
        assert spoken.pronounced("Traefik") == "Traefik"

    def test_a_term_needs_how_it_is_said(self, client: TestClient) -> None:
        response = client.post(self.SAID, data={"term": "Illiana", "say": " "})

        assert response.status_code == 422
        one(response.text, "#voice-pronunciation [role=alert]")
        assert "Illiana" not in self._said(response.text)
