"""The Overseer AI page's Voice section, in two tabs. Design puts a voice
profile's voice together: who it sounds like narrows the voices, a premade
style and its dials say how, heard unsaved and saved. Models is one tight
table: what the active profile uses, every model and every voice, each a
row the page's filters narrow (``data-facets``), each voice playing on a
model that speaks it, Use putting one on the active profile. Below it, a
line said in a chosen voice and an audio file transcribed."""

from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

pytest.importorskip("app.services.ai.domains.voice", reason="no voice in this stack")
# The page changes the voice profile, which only a database keeps.
pytest.importorskip(
    "app.services.ai.domains.voice.profiles", reason="no voice profiles"
)

from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from app.components.web_frontend import overseer_ai_voice  # noqa: E402
from app.components.web_frontend.chat_surface import HAS_CALLS  # noqa: E402
from app.components.web_frontend.overseer_ai_common import section_url  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.services.ai.domains.voice import (  # noqa: E402
    overview,
    profiles,
    pronunciations,
    queries,
    spoken,
)
from app.services.ai.domains.voice.catalog import get_tts_model  # noqa: E402
from app.services.ai.domains.voice.tts import server  # noqa: E402
from app.services.ai.models.voice import VoiceProfile  # noqa: E402
from tests._voice_catalog import keep_voice_settings, only_profile  # noqa: E402
from tests._voice_settings import A_CLIP  # noqa: E402
from tests.web.dom import (  # noqa: E402
    asked,
    location,
    none,
    one,
    row_text,
    select,
    text,
    triggers,
)
from tests.web.overseer import AI, on_session, sign_in, status_with  # noqa: E402

PAGE = "/overseer/services/ai"
PARTIALS = "/partials/overseer/ai"
ROWS = "#ai-voice-rows tr"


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
def _no_library(monkeypatch: pytest.MonkeyPatch) -> None:
    """Gemini's voice library is asked over the network: never here."""
    from app.services.ai.domains.voice import library

    monkeypatch.setattr(library, "TRIED", {"gemini"})
    monkeypatch.setattr(library, "KEPT", {})


@pytest.fixture
async def hers(async_db_session: AsyncSession) -> VoiceProfile:
    return await only_profile(async_db_session)


def _voice(client: TestClient, tab: str = "models", **query: str) -> str:
    """The Voice section's tab: Models (its table) unless asked for Profiles."""
    params = query | ({} if tab == "profiles" else {"tab": tab})
    response = client.get(f"{PAGE}/voice", params=params)
    assert response.status_code == 200, response.text
    return response.text


# The tab twice in turn, the banner on and then off: its reads repeat.
@pytest.mark.queryspy(allow_n_plus_one=True)
@pytest.mark.parametrize("tab", ["profiles", "clips", "models"])
async def test_profiles_that_failed_to_load_are_a_banner_on_every_tab(
    client: TestClient,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
    tab: str,
) -> None:
    monkeypatch.setattr(profiles, "unloaded", [profiles.UNLOADED])
    assert text(one(_voice(client, tab), "[data-voice-unloaded]")) == profiles.UNLOADED
    monkeypatch.setattr(profiles, "unloaded", [])
    none(_voice(client, tab), "[data-voice-unloaded]")


def _rows(html: str, kind: str) -> list[Any]:
    return select(html, f'{ROWS}[data-facet-kind="{kind}"]')


def _row(html: str, kind: str, name: str) -> Any:
    # A word of its own: "Kore" is in "Korean" (a Qwen voice's language).
    [found] = [r for r in _rows(html, kind) if name in text(r).split()]
    return found


async def test_what_is_in_use_leads_the_models(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _voice(client)
    used = _rows(html, "use")

    # Then calls, where a live engine is set up.
    assert [text(r.cssselect("td")[0]) for r in used] == ["Speaking", "Listening"]
    assert "tts-1" in text(used[0]) and "alloy" in text(used[0])
    assert "OPENAI_API_KEY" in text(used[0])  # named, since it is missing


async def test_every_model_and_voice_is_a_row_the_filters_narrow(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _voice(client)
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
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the inference component tracks the speech server, Inference >
    Speech shows it whole: its rows lead there."""
    pytest.importorskip("app.components.inference.sampler", reason="no inference")
    from app.services.ai.domains.voice import library
    from app.services.ai.domains.voice.tts import server

    url = "http://localhost:8880/v1"
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", url)
    monkeypatch.setattr(library, "TRIED", {"gemini", server.SERVER.prefix + url})

    html = _voice(client)

    served = select(
        html, f'{ROWS}[data-facet-provider="{server.SERVER.provider.value}"]'
    )
    assert served
    for row in served:
        link = one(row, "a[data-speech-page]")
        assert link.get("href") == overseer_ai_voice.SPEECH_PAGE
    assert not select(_row(html, "voice", "Kore"), "a[data-speech-page]")


async def test_each_voice_plays_on_a_model_that_speaks_it(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tts-1 is in use, and does not speak marin: its row plays marin on
    one that does, as the preview route picks (``speaking_model``)."""
    for key in ("OPENAI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.setattr(settings, key, "set")
    html = _voice(client)

    for name in ("Marin", "Alloy", "Kore"):
        play = one(_row(html, "voice", name), "[data-speak]")
        assert play.get("data-speak").startswith("/api/v1/voice/preview/")
    assert "model=tts-1" in one(_row(html, "voice", "Alloy"), "[data-speak]").get(
        "data-speak"
    )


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
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200, response.text
    await async_db_session.refresh(hers)
    assert hers.voice == "marin"
    assert hers.tts_model == "gpt-realtime-2.1-mini"
    assert settings.TTS_VOICE == "marin"
    assert "marin" in text(_rows(_voice(client), "use")[0])


async def test_a_voice_for_another_engine_is_hers_there(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """A Gemini voice is hers on Gemini, and she is spoken there: what is
    used is what is heard. One voice: her OpenAI one goes."""
    client.post(
        f"{PARTIALS}/voice/use",
        data={"tts_voice": "Kore"},
        headers={"HX-Request": "true"},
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
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200, response.text
    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and "voice catalog" in toast["text"]
    await async_db_session.refresh(hers)
    assert hers.voice == before


async def test_another_profile_is_made_the_one_in_use(
    client: TestClient,
    hers: VoiceProfile,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    plain = VoiceProfile(name="Plain", tts_provider="openai", voice="nova")
    async_db_session.add(plain)
    await async_db_session.commit()

    client.post(f"{PARTIALS}/voice/profile", data={"profile_id": plain.id})

    assert settings.TTS_VOICE == "nova"


async def test_one_that_cannot_be_heard_is_refused_with_why(
    client: TestClient,
    hers: VoiceProfile,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its engine's key missing: a call on it would be silent."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", None)
    plain = VoiceProfile(name="Plain", tts_provider="openai", voice="nova")
    async_db_session.add(plain)
    await async_db_session.commit()

    response = client.post(
        f"{PARTIALS}/voice/profile",
        data={"profile_id": plain.id},
        headers={"HX-Request": "true"},
    )

    assert "OPENAI_API_KEY missing" in triggers(response)["toast"]["text"]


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
    html = _voice(client, "profiles")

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


@pytest.mark.queryspy(allow_n_plus_one=True)  # the page, then its dialog posts
async def test_a_new_profile_starts_blank_at_its_voice(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    hers.extra = "Slowly."
    async_db_session.add(hers)
    await async_db_session.commit()
    page = _voice(client, "profiles")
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
        headers={"HX-Request": "true"},
    )

    assert response.status_code == 200, response.text
    [copied] = [
        p
        for p in await profiles.list_profiles(async_db_session)
        if p.name == "Hers copy"
    ]
    assert copied.voice == hers.voice and not copied.is_active


def _editor(client: TestClient, profile: VoiceProfile, **query: str) -> str:
    return _voice(client, "profiles", profile=str(profile.id), **query)


# Each test posts, then reads back what it changed: the reads repeat.
@pytest.mark.queryspy(allow_n_plus_one=True)
class TestRenamingAndDeleting:
    """A profile is renamed and deleted where it is designed, its editor;
    the one in use is never deleted: something must always speak."""

    async def test_renaming_keeps_how_she_sounds(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        form = one(_editor(client, hers), "form[data-voice-rename]")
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
        title, button = asked(client, one(_editor(client, nova), "[data-voice-delete]"))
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
        none(_editor(client, hers), "[data-voice-delete]")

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
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.save(async_db_session, "Traefik", "traffic")

        html = _voice(client, "pronunciation")

        assert self._said(html)["Traefik"] == "traffic"
        form = one(html, "#voice-pronunciation form")
        assert form.get("hx-post") == self.SAID
        assert form.get("hx-target") == "#voice-pronunciation"

    async def test_a_saved_term_is_said_its_way_from_the_next_turn(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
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
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        client.post(self.SAID, data={"term": "redis", "say": "ree-dis"})
        client.post(self.SAID, data={"term": "Redis", "say": "red-dis"})

        assert spoken.pronounced("Redis") == "red-dis"
        rows = await queries.pronunciations(async_db_session)
        assert [r.say for r in rows if r.key == "redis"] == ["red-dis"]

    async def test_any_term_can_go_and_is_then_said_as_written(
        self, client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
    ) -> None:
        await pronunciations.save(async_db_session, "Traefik", "traffic")
        listed = _voice(client, "pronunciation")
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

    def test_a_term_needs_how_it_is_said(
        self, client: TestClient, hers: VoiceProfile
    ) -> None:
        response = client.post(self.SAID, data={"term": "Illiana", "say": " "})

        assert response.status_code == 422
        one(response.text, "#voice-pronunciation [role=alert]")
        assert "Illiana" not in self._said(response.text)


async def test_the_voice_step_opens_on_the_profiles_voice(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only voices that can be heard are listed; a provider without its key
    is one line saying what it needs."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _editor(client, hers)

    assert (
        one(html, "[data-voice-chosen] input[name=voice][checked]").get("value")
        == "alloy"
    )
    assert one(html, "[aria-current=step]").get("value") == "voice"
    assert "GOOGLE_API_KEY" in row_text(html, "[data-voice-locked]", "Gemini")
    assert not html.count('data-voice-card="Kore"')


async def test_opened_on_one_engine_it_lists_that_engines_voices_alone(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The call dialog's Pick on an engine: its voices, and no other
    engine's lock (Gemini's missing key says nothing about OpenAI)."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _editor(client, hers, filtered="1", provider="openai")

    cards = select(html, "[data-voice-card]")
    assert cards and all("OpenAI" in text(c) for c in cards)
    assert not select(html, "[data-voice-locked]")


async def test_the_delivery_step_says_who_was_picked(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _editor(client, hers, go="delivery", step="voice", voice="marin")

    chosen = one(html, "[data-voice-chosen]")
    assert "Marin" in text(chosen) and "Warm" in text(chosen)
    one(chosen, "[data-speak]")


async def test_each_style_plays_with_the_fine_tuning_kept(
    client: TestClient, hers: VoiceProfile
) -> None:
    """A style's play is that style as it would be picked: its dials, and
    the accent, speed and anything extra already chosen."""
    html = _editor(
        client,
        hers,
        step="delivery",
        voice="marin",
        accent="british",
        speed="1.2",
        was_style="",
    )

    played = one(html, '[data-voice-style="calm"] [data-speak]').get("data-speak")
    query = dict(parse_qsl(played.split("?", 1)[1]))
    assert (query["style"], query["pace"], query["accent"], query["speed"]) == (
        "calm",
        "slow",
        "british",
        "1.2",
    )


async def test_a_style_just_picked_sets_the_dials_and_each_style_plays(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _editor(
        client,
        hers,
        step="delivery",
        voice="alloy",
        model="gpt-4o-mini-tts",  # one that follows delivery
        style="calm",
        was_style="",
    )

    assert one(html, "input[name=pace][value=slow]").get("checked") is not None
    calm = one(html, '[data-voice-style="calm"] [data-speak]')
    assert calm.get("data-speak").startswith("/api/v1/voice/design/preview?")
    one(html, "input[type=hidden][name=voice][value=alloy]")  # carried


async def test_the_review_says_what_is_sent_and_hears_it_unsaved(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _editor(
        client,
        hers,
        go="review",
        step="delivery",
        voice="marin",
        style="calm",
        was_style="calm",
    )

    assert text(one(html, "[data-voice-instructions]")).startswith("Voice Affect: Calm")
    listen = one(html, "form[data-voice-design] [data-speak]")
    assert listen.get("data-speak") == "/api/v1/voice/design/preview"
    assert listen.get("data-speak-form") is not None
    one(html, "input[type=hidden][name=voice][value=marin]")


async def _calls_on(
    session: AsyncSession, monkeypatch: pytest.MonkeyPatch, key: str
) -> None:
    """Calls run on the seeded engine ``key``."""
    from app.services.ai.domains.voice import live_engines
    from tests._voice_catalog import seed_voice_catalog

    await seed_voice_catalog(session)
    await live_engines.seed_missing(session)
    monkeypatch.setattr(settings, "VOICE_LIVE_ENGINE", key)


async def test_the_review_says_what_a_call_speaks_her_in(
    client: TestClient,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
    async_db_session: AsyncSession,
) -> None:
    """A realtime call speaks her voice on its own vendor, not the one she
    reads aloud in: the review says which, and what of her it takes, as
    edited (the call page's Speaks-as line). Without calls it says none."""
    await _calls_on(async_db_session, monkeypatch, "gpt-realtime-2.1")
    html = _editor(
        client,
        hers,
        go="review",
        step="delivery",
        voice="marin",
        style="calm",
        was_style="calm",
        speed="1.2",
    )

    if not HAS_CALLS:
        none(html, "[data-voice-on-calls]")
        return
    on_calls = one(html, "[data-voice-on-calls] [data-speaking]")
    assert text(on_calls).endswith(": Marin · her style · 1.2×")


@pytest.mark.skipif(not HAS_CALLS, reason="this install holds no calls")
async def test_a_chain_speaks_as_she_reads_aloud_so_says_nothing_more(
    client: TestClient,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
    async_db_session: AsyncSession,
) -> None:
    from app.services.ai.domains.voice import live_engines

    await _calls_on(async_db_session, monkeypatch, "gpt-realtime-2.1")
    monkeypatch.setattr(live_engines, "chained", lambda engine: True)
    html = _editor(client, hers, go="review", step="delivery", voice="marin")

    none(html, "[data-voice-on-calls]")


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_save_puts_the_design_on_the_profile(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    form = {
        "profile": str(hers.id),
        "voice": "marin",
        "style": "support",
        "was_style": "support",
        "pace": "slow",
        "energy": "low",
        "emotion": "warm",
        "accent": "british",
        "speed": "1.1",
        "extra": "Say Aegis as EE-jis.",
    }

    response = client.post(f"{PARTIALS}/voice/design", data=form)

    assert response.status_code == 200, response.text
    await async_db_session.refresh(hers)
    assert hers.voice == "marin"
    assert hers.tts_model == "gpt-realtime-2.1-mini"
    assert (hers.accent, hers.extra) == ("british", "Say Aegis as EE-jis.")
    from tests._voice_catalog import told

    assert told(settings).endswith("Say Aegis as EE-jis.")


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
    from fastapi import HTTPException

    async def transcribe(audio: Any) -> Any:
        raise HTTPException(status_code=400, detail="Unsupported audio format: txt")

    monkeypatch.setattr(overseer_ai_voice, "transcribe", transcribe)
    response = client.post(
        f"{PARTIALS}/voice/transcribe",
        files={"audio": ("notes.txt", b"hi", "text/plain")},
    )
    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and "Unsupported audio format" in toast["text"]


async def test_a_line_is_said_in_a_voice_picked_by_provider(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Under the table, the voices offered to say a line are the ones that
    can be heard here, under their providers, starting on the one in use."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _voice(client)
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


async def test_only_a_speech_model_that_says_her_voice_is_offered(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hers is alloy: tts-1-hd says it, Gemini's models do not. A Use
    there would be refused (her on Gemini is another profile), so none is
    offered."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "set")
    html = _voice(client)

    one(_row(html, "tts", "tts-1-hd"), "[data-voice-use]")
    none(_row(html, "tts", "gemini-3.8-flash-tts"), "[data-voice-use]")


async def test_a_provider_without_its_key_says_so_instead_of_playing(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With no GOOGLE_API_KEY, a Gemini voice cannot speak: offered, a Use
    would leave the stack with no voice at all. It says what it needs."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    kore = _row(_voice(client), "voice", "Kore")

    assert not kore.cssselect("[data-speak], [data-voice-use]")
    assert "GOOGLE_API_KEY missing" in text(kore)


async def test_the_model_step_offers_the_models_that_speak_it(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _editor(client, hers, go="model")

    models = [m.get("value") for m in select(html, "input[name=model]")]
    assert "tts-1" in models and "gpt-4o-mini-tts" in models
    assert one(html, "input[name=model][checked]").get("value") == "tts-1"


async def test_delivery_on_a_model_that_ignores_it_is_off_and_names_one_that_follows(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """tts-1 follows no delivery instructions: the styles are shown off,
    kept as they were, no free text, and the step names a model that would
    take them."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = _editor(
        client,
        hers,
        go="delivery",
        step="voice",
        voice="alloy",
        model="tts-1",
        style="calm",
    )
    mini = get_tts_model("gpt-4o-mini-tts")

    assert "tts-1" in text(one(html, "[data-voice-chosen]"))
    assert mini is not None and mini.name in text(one(html, "[data-voice-ignores]"))
    assert one(html, "fieldset[data-voice-delivery]").get("disabled") is not None
    none(html, "textarea[name=extra]")
    # How she words things holds on any model: never switched off.
    assert select(html, "[data-voice-writes] input[name=writes]")
    none(html, "fieldset[data-voice-delivery] input[name=writes]")
    one(html, "input[type=hidden][name=style][value=calm]")  # carried
    one(html, "input[type=hidden][name=model][value=tts-1]")  # carried


@pytest.mark.queryspy(allow_n_plus_one=True)  # two pages in turn
async def test_each_step_plays_the_design_as_chosen_so_far(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    for step in ("voice", "delivery"):
        html = _editor(client, hers, go=step, step="voice", voice="alloy")

        one(html, "[data-voice-chosen] [data-speak][data-speak-form]")


@pytest.mark.queryspy(allow_n_plus_one=True)  # two pages in turn
async def test_a_voice_only_one_model_says_is_spoken_on_it_without_a_choice(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    hers.tts_provider, hers.voice = "mlx_audio", A_CLIP
    hers.tts_model = server.QWEN_BASE
    async_db_session.add(hers)
    await async_db_session.commit()

    html = _editor(client, hers)
    skipped = _editor(client, hers, go="model", step="voice")

    none(html, "[data-voice-model]")
    none(html, "nav [name=go][value=model]")  # its step left out
    one(html, f"input[type=hidden][name=model][value='{server.QWEN_BASE}']")
    assert "ignores delivery" in text(one(html, "[data-voice-spoken-on]"))
    assert one(skipped, "input[name=step]").get("value") == "delivery"


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_fine_tune_offers_an_accent_only_where_the_model_steers_it(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "set")
    openai = _editor(
        client,
        hers,
        go="delivery",
        step="voice",
        voice="marin",
        model="gpt-4o-mini-tts",
    )
    gemini = _editor(
        client,
        hers,
        go="delivery",
        step="voice",
        voice="Kore",
        model="gemini-3.8-flash-tts",
    )

    chips = "input[name=accent]:not([type=hidden])"
    assert select(openai, chips)
    assert not select(gemini, chips)  # the saved accent rides along hidden
    assert "comes with the voice" in text(one(gemini, "[data-voice-accent-note]"))


async def test_fine_tune_stays_open_as_the_form_redraws(
    client: TestClient, hers: VoiceProfile
) -> None:
    """Every pick redraws the form: Fine-tune is a fold, so the page keeps
    it as the person left it instead of shutting it each time."""
    page = _editor(client, hers, go="delivery", step="voice", voice="marin")

    assert 'data-fold="voice-fine-tune"' in page


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_speed_is_offered_only_where_the_model_takes_one(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "set")
    openai = _editor(
        client,
        hers,
        go="delivery",
        step="voice",
        voice="marin",
        model="gpt-realtime-2.1-mini",
    )
    gemini = _editor(
        client,
        hers,
        go="delivery",
        step="voice",
        voice="Kore",
        model="gemini-3.8-flash-tts",
    )

    assert 'type="range" name="speed"' in openai and 'max="1.5"' in openai
    assert 'type="range" name="speed"' not in gemini
    assert 'type="hidden" name="speed"' in gemini  # the saved speed rides along


# Each step reads the call setup once (as each request does); the
# test takes 4 on purpose, so 5 would be one read too many.
@pytest.mark.queryspy(threshold=5)
async def test_editing_opens_fine_tune_on_what_was_tuned(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """A profile opened to edit shows everything it was saved with: its
    Fine-tune picks are not hidden in a closed fold."""
    from app.services.ai.domains.voice.delivery import Delivery, styled

    await _speaks_marin(async_db_session, hers)

    async def fine_tune(delivery: dict[str, Any]) -> Any:
        hers.sqlmodel_update(Delivery(**delivery).model_dump())
        async_db_session.add(hers)
        await async_db_session.commit()
        html = _editor(client, hers, go="delivery")
        return one(html, 'details[data-fold="voice-fine-tune"]')

    calm = styled("support").model_dump()
    assert (await fine_tune(calm | {"pace": "brisk", "accent": "british"})).get(
        "open"
    ) is not None
    assert (await fine_tune(calm | {"extra": "Say Aegis as EE-jis."})).get(
        "open"
    ) is not None
    assert (await fine_tune(calm)).get("open") is None


async def _speaks_marin(session: AsyncSession, hers: VoiceProfile) -> None:
    """Hers is marin, on a model that speaks her."""
    hers.voice, hers.tts_model = "marin", "gpt-realtime-2.1-mini"
    session.add(hers)
    await session.commit()


def _cards(html: str) -> list[str]:
    return [c.get("data-voice-card") for c in select(html, "[data-voice-card]")]


def _ticked(html: str, name: str) -> list[str]:
    return [i.get("value") for i in select(html, f"input[name={name}][checked]")]


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both speech servers you run set up, at addresses of their own."""
    monkeypatch.setattr(settings, "SPEECH_BASE_URL", "http://server:8880/v1")
    monkeypatch.setattr(settings, "MLX_AUDIO_BASE_URL", "http://server:8881/v1")


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both providers' voices can be heard."""
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", "set")


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_the_voice_step_opens_on_who_the_voice_is(
    client: TestClient, hers: VoiceProfile, heard: None, async_db_session: AsyncSession
) -> None:
    """Opened, the chosen voice is pinned above the search, which is for
    voices like it: its provider and accent."""
    await _speaks_marin(async_db_session, hers)

    html = _editor(client, hers)

    assert "Marin" in text(one(html, "[data-voice-chosen]"))
    assert "marin" not in _cards(html)  # pinned, not listed again
    assert _ticked(html, "provider") == ["openai"]
    assert _ticked(html, "accent_of") == ["General American"]
    assert not _ticked(html, "gender") and not _ticked(html, "family")
    assert {"cedar", "alloy"} <= set(_cards(html))


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
async def test_the_filters_narrow_and_a_cleared_one_stays_cleared(
    client: TestClient, hers: VoiceProfile, heard: None
) -> None:
    men = _editor(client, hers, filtered="1", provider="openai", gender="male")
    every = _editor(client, hers, filtered="1")  # every filter cleared

    assert "onyx" in _cards(men) and "marin" not in _cards(men)
    assert {"marin", "Kore"} <= set(_cards(every))
    assert not _ticked(every, "gender")


@pytest.mark.usefixtures("served")
async def test_an_accent_the_provider_leaves_no_voice_of_is_let_go(
    client: TestClient, hers: VoiceProfile, heard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """British ticked on Kokoro, then the provider changed to one with no
    British voice: the accent is no longer offered, so it no longer
    narrows (it would empty the list with nothing ticked to clear)."""
    html = _editor(
        client, hers, filtered="1", provider="mlx_audio", accent_of="British"
    )

    assert "mlx_audio:serena" in _cards(html)


# Each step reads the call setup once (as each request does); the
# test takes 3 on purpose, so 4 would be one read too many.
@pytest.mark.queryspy(threshold=4)
async def test_accents_are_grouped_by_language_and_a_language_takes_them_all(
    client: TestClient, hers: VoiceProfile, heard: None
) -> None:
    """OpenAI's voices speak two accents; a language ticked takes every
    accent of it."""
    openai = _editor(client, hers, filtered="1", provider="openai")
    english = _editor(client, hers, filtered="1", provider="openai", language="English")
    british = _editor(
        client, hers, filtered="1", provider="openai", accent_of="British"
    )

    options = select(
        openai,
        "[data-checklist] input[name=language], [data-checklist] input[name=accent_of]",
    )
    assert [(o.get("name"), o.get("value")) for o in options] == [
        ("language", "English"),
        ("accent_of", "British"),
        ("accent_of", "General American"),
    ]
    assert {"fable", "marin"} <= set(_cards(english))
    assert _cards(british) == ["fable"]


# Each step reads the call setup once (as each request does); the
# test takes 3 on purpose, so 4 would be one read too many.
@pytest.mark.queryspy(threshold=4)
async def test_the_library_is_one_search_away(
    client: TestClient, hers: VoiceProfile, heard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gemini's library runs to thousands: searched and filtered like any
    voice, the first few listed and how many more there are said."""
    from app.services.ai.domains.voice import finder, library
    from app.services.ai.domains.voice.models import VoiceInfo

    amelia = VoiceInfo(
        id="voice_en_gb_amelia",
        name="Amelia",
        provider_id="gemini",
        model_ids=["gemini-3.8-flash-tts"],
        description="Soft, calm voice.",
        gender="female",
        tone="Soft",
        accent="Glasgow English",
    )
    monkeypatch.setattr(library, "KEPT", {amelia.id: amelia})
    monkeypatch.setattr(finder, "LIMIT", 5)

    glasgow = _editor(client, hers, filtered="1", accent_of="Glasgow English")
    searched = _editor(client, hers, filtered="1", q="amelia")
    gemini = _editor(client, hers, filtered="1", provider="gemini")

    assert _cards(glasgow) == _cards(searched) == ["voice_en_gb_amelia"]
    assert len(_cards(gemini)) == 5
    assert "The first 5 of 31" in text(one(gemini, "[data-voice-more]"))


async def test_a_search_that_matches_nothing_says_so(
    client: TestClient, hers: VoiceProfile, heard: None
) -> None:
    """The chosen voice stays pinned, so the list going empty is said, not
    left looking as if nothing happened."""
    html = _editor(client, hers, filtered="1", q="nobody-sounds-like-this")

    assert one(html, "[data-voice-chosen]") and not _cards(html)
    assert "clear a filter" in text(one(html, "[data-voice-none]"))


async def test_each_voice_shows_its_providers_mark(
    client: TestClient, hers: VoiceProfile, heard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every voice wears its provider's logo, the catalog's mark the
    Providers page shows (Gemini's is Google's); one without a mark shows
    its initial."""
    from app.services.ai.domains.voice import design

    async def marks(db: Any, orgs: Any) -> dict[str, str]:
        return {"openai": "iVBORw0KGgo="}  # Google's not held

    monkeypatch.setattr(design, "org_icons", marks)
    html = _editor(client, hers, filtered="1", provider=["openai", "gemini"])

    marin = one(html, '[data-voice-card="marin"] img')
    assert marin.get("src").endswith("/icons/openai")
    assert not select(html, '[data-voice-card="Kore"] img')
    chosen = one(html, "[data-voice-chosen] img")  # Alloy's, OpenAI
    assert chosen.get("src").endswith("/icons/openai")


@pytest.mark.usefixtures("served")
async def test_a_voice_a_server_of_yours_speaks_wears_the_mark_it_ships_with(
    client: TestClient, hers: VoiceProfile, heard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Kokoro-FastAPI has no catalog org to hold a mark: its own ships with
    the app."""
    html = _editor(client, hers, filtered="1", provider="local_server")

    heart = one(html, '[data-voice-card="local_server:af_heart"] img')
    assert heart.get("src").startswith("/static/marks/kokoro.png")


@pytest.mark.usefixtures("served")
async def test_qwens_voices_wear_qwens_catalog_mark(
    client: TestClient, hers: VoiceProfile, heard: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mlx-audio speaks Qwen's voices: they wear the mark the catalog holds
    for Qwen, as OpenAI's wear OpenAI's."""
    from app.services.ai.domains.voice import design
    from app.services.ai.domains.voice.models import TTS_ORGS, TTSProvider

    qwen = TTS_ORGS[TTSProvider.MLX_AUDIO]

    async def marks(db: Any, orgs: Any) -> dict[str, str]:
        return {qwen: "iVBORw0KGgo="}

    monkeypatch.setattr(design, "org_icons", marks)
    html = _editor(client, hers, filtered="1", provider="mlx_audio")

    serena = one(html, '[data-voice-card="mlx_audio:serena"] img')
    assert serena.get("src").endswith(f"/icons/{qwen}")


async def test_each_voice_plays_on_the_model_picked(
    client: TestClient, hers: VoiceProfile, heard: None
) -> None:
    """Listen beside a voice plays it on the model picked below (where that
    model speaks it), not on the voice's own default."""
    html = _editor(
        client, hers, filtered="1", provider="gemini", voice="Kore",
        model="gemini-3.8-flash-lite-tts",
    )  # fmt: skip

    puck = one(html, '[data-voice-card="Puck"] [data-speak]').get("data-speak")
    assert puck.endswith("/Puck?model=gemini-3.8-flash-lite-tts")


@pytest.mark.usefixtures("served")
@pytest.mark.queryspy(allow_n_plus_one=True)  # two editors, one after the other
async def test_a_kokoro_voice_offers_blend_rows_and_others_do_not(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Kokoro voice is mixed on the Voice step: a row per part, its weight
    and a remove, and a "+ Blend" on each other Kokoro voice the filters
    leave; a voice that cannot blend has none of it."""
    blend = "local_server:bf_emma(2)+af_heart"
    html = _editor(client, hers, voice=blend, filtered="1", provider="local_server")
    qwen = _editor(client, hers, voice="mlx_audio:serena")

    rows = select(html, "[data-voice-blend] [data-blend-part]")
    assert [one(r, "input[type=hidden]").get("value") for r in rows] == [
        "bf_emma",
        "af_heart",
    ]
    assert one(rows[0], "input[name=weight0]").get("value") == "2"
    assert one(rows[1], "button[name=blend_drop]").get("value") == "1"
    assert one(html, "input[name=blend_of]").get("value") == blend
    add = one(html, '[data-voice-card="local_server:af_sky"] button[name=blend_add]')
    assert add.get("value") == "local_server:af_sky"
    assert not select(
        html, '[data-voice-card="local_server:af_heart"] [name=blend_add]'
    )
    assert not select(qwen, "[data-voice-blend], button[name=blend_add]")


@pytest.mark.queryspy(allow_n_plus_one=True)  # two editors, one after the other
async def test_any_voice_but_a_clip_can_be_made_a_clip(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _editor(client, hers, voice="mlx_audio:serena")
    clip = _editor(client, hers, voice=A_CLIP)

    clone = one(html, "[data-voice-chosen] [data-voice-clone]")
    assert clone.get("hx-post") == f"{PARTIALS}/voice/clips/clone"
    none(clip, "[data-voice-clone]")


def _wav() -> bytes:
    """A tenth of a second of silence."""
    from app.services.ai.domains.voice.tts.realtime import wav

    return wav(b"\0\0" * 2_400)


async def test_clone_makes_a_clip_and_opens_the_editor_on_it(
    client: TestClient,
    hers: VoiceProfile,
    clip_speech: list[Any],
    async_db_session: AsyncSession,
) -> None:
    """The rest of the editor's choices ride along; the voice's own (its
    model) do not, so Base, the one model that says a clip, is picked."""
    from app.services.ai.domains.voice import clips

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


async def _clip(db: AsyncSession, name: str, source: str = "") -> Any:
    from app.services.ai.domains.voice import clips

    return await clips.made(db, name, _wav(), "Hello there.", source)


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
    lily = await _clip(async_db_session, "Lily", "local_server:bf_lily")
    hers.voice = server.clip_voice(lily.id)
    async_db_session.add(hers)
    await async_db_session.commit()

    html = _voice(client, "clips")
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
    sync = one(_voice(client, "clips", clip=str(lily.id)), "[data-drawer-sync]")
    assert sync.get("data-drawer-url") == overseer_ai_voice.clip_drawer_url(lily.id)


@pytest.mark.queryspy(allow_n_plus_one=True)  # two drawers in turn
async def test_the_drawer_renames_a_clip_and_rewords_one_uploaded(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    gran = await _clip(async_db_session, "Gran")
    lily = await _clip(async_db_session, "Lily", "local_server:bf_lily")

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

    saved = client.post(
        f"{PARTIALS}/voice/clips/{lily.id}", data={"name": "Lily B", "words": ""}
    )
    assert location(saved).endswith(f"clip={lily.id}")


async def test_no_clips_is_the_empty_state(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = _voice(client, "clips")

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
    client: TestClient,
    hers: VoiceProfile,
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.services.ai.domains.voice import clips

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
    lily = await _clip(async_db_session, "Lily", "local_server:bf_lily")
    hers.voice = server.clip_voice(lily.id)
    async_db_session.add(hers)
    await async_db_session.commit()

    response = client.delete(f"{PARTIALS}/voice/clips/{lily.id}")

    toast = triggers(response)["toast"]
    assert toast["tone"] == "error" and hers.name in toast["text"]
