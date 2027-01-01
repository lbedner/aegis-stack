"""Overseer's Voice page, a voice profile's editor, a step at a time: who
she sounds like narrows the voices, then the model that says it, a premade
style and its dials say how, heard unsaved and saved."""

from typing import Any
from urllib.parse import parse_qsl

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.components.web_frontend.chat_surface import HAS_CALLS
from app.core.config import settings
from app.services.ai.domains.voice import design, finder, library, live_engines
from app.services.ai.domains.voice.catalog import get_tts_model
from app.services.ai.domains.voice.delivery import Delivery, styled
from app.services.ai.domains.voice.models import TTS_ORGS, TTSProvider, VoiceInfo
from app.services.ai.domains.voice.tts import server
from app.services.ai.models.voice import VoiceProfile
from tests._voice_catalog import seed_engines, told
from tests._voice_settings import A_CLIP
from tests.web import voice_page
from tests.web.dom import (
    none,
    one,
    row_text,
    select,
    text,
)
from tests.web.voice_page import PARTIALS, editor, speaks_marin

client = voice_page.client
no_library = voice_page.no_library
hers = voice_page.hers
served = voice_page.served
heard = voice_page.heard
pytestmark = pytest.mark.usefixtures("hers")


async def test_the_voice_step_opens_on_the_profiles_voice(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only voices that can be heard are listed; a provider without its key
    is one line saying what it needs."""
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "set")
    html = editor(client, hers)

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
    html = editor(client, hers, filtered="1", provider="openai")

    cards = select(html, "[data-voice-card]")
    assert cards and all("OpenAI" in text(c) for c in cards)
    assert not select(html, "[data-voice-locked]")


@pytest.mark.usefixtures("heard")
async def test_the_delivery_step_says_who_was_picked(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = editor(client, hers, go="delivery", step="voice", voice="marin")

    chosen = one(html, "[data-voice-chosen]")
    assert "Marin" in text(chosen) and "Warm" in text(chosen)
    one(chosen, "[data-speak]")


async def test_each_style_plays_with_the_fine_tuning_kept(
    client: TestClient, hers: VoiceProfile
) -> None:
    """A style's play is that style as it would be picked: its dials, and
    the accent, speed and anything extra already chosen."""
    html = editor(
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
    html = editor(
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
    html = editor(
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
    await seed_engines(session)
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
    html = editor(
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
    await _calls_on(async_db_session, monkeypatch, "gpt-realtime-2.1")
    monkeypatch.setattr(live_engines, "chained", lambda engine: True)
    html = editor(client, hers, go="review", step="delivery", voice="marin")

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
    assert told(settings).endswith("Say Aegis as EE-jis.")


@pytest.mark.usefixtures("heard")
async def test_the_model_step_offers_the_models_that_speak_it(
    client: TestClient, hers: VoiceProfile
) -> None:
    html = editor(client, hers, go="model")

    models = [m.get("value") for m in select(html, "input[name=model]")]
    assert "tts-1" in models and "gpt-4o-mini-tts" in models
    assert one(html, "input[name=model][checked]").get("value") == "tts-1"


@pytest.mark.usefixtures("heard")
async def test_delivery_on_a_model_that_ignores_it_is_off_and_names_one_that_follows(
    client: TestClient, hers: VoiceProfile
) -> None:
    """tts-1 follows no delivery instructions: the styles are shown off,
    kept as they were, no free text, and the step names a model that would
    take them."""
    html = editor(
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
@pytest.mark.usefixtures("heard")
async def test_each_step_plays_the_design_as_chosen_so_far(
    client: TestClient, hers: VoiceProfile
) -> None:
    for step in ("voice", "delivery"):
        html = editor(client, hers, go=step, step="voice", voice="alloy")

        one(html, "[data-voice-chosen] [data-speak][data-speak-form]")


@pytest.mark.queryspy(allow_n_plus_one=True)  # two pages in turn
async def test_a_voice_only_one_model_says_is_spoken_on_it_without_a_choice(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    hers.tts_provider, hers.voice = "mlx_audio", A_CLIP
    hers.tts_model = server.QWEN_BASE
    async_db_session.add(hers)
    await async_db_session.commit()

    html = editor(client, hers)
    skipped = editor(client, hers, go="model", step="voice")

    none(html, "[data-voice-model]")
    none(html, "nav [name=go][value=model]")  # its step left out
    one(html, f"input[type=hidden][name=model][value='{server.QWEN_BASE}']")
    assert "ignores delivery" in text(one(html, "[data-voice-spoken-on]"))
    assert one(skipped, "input[name=step]").get("value") == "delivery"


ACCENTS = "input[name=accent]:not([type=hidden])"
SPEED = "input[type=range][name=speed][max='1.5']"
# Follows neither: its voices come with an accent, and speak at their own pace.
KORE = {"voice": "Kore", "model": "gemini-3.8-flash-tts"}


@pytest.mark.parametrize(
    ("picked", "dial", "offered"),
    [
        ({"voice": "marin", "model": "gpt-4o-mini-tts"}, ACCENTS, True),
        ({"voice": "marin", "model": "gpt-realtime-2.1-mini"}, SPEED, True),
        (KORE, ACCENTS, False),
        (KORE, "input[type=range][name=speed]", False),
    ],
)
@pytest.mark.usefixtures("heard")
async def test_fine_tune_offers_only_what_the_model_steers(
    client: TestClient,
    hers: VoiceProfile,
    picked: dict[str, str],
    dial: str,
    offered: bool,
) -> None:
    html = editor(client, hers, go="delivery", step="voice", **picked)

    assert bool(select(html, dial)) is offered


@pytest.mark.usefixtures("heard")
async def test_what_the_model_does_not_steer_is_kept_and_said(
    client: TestClient, hers: VoiceProfile
) -> None:
    """The saved accent and speed ride along, for a model that takes them."""
    html = editor(client, hers, go="delivery", step="voice", **KORE)

    one(html, "input[type=hidden][name=accent]")
    one(html, "input[type=hidden][name=speed]")
    assert "comes with the voice" in text(one(html, "[data-voice-accent-note]"))


# Each step reads the call setup once (as each request does); the
# test takes 4 on purpose, so 5 would be one read too many.
@pytest.mark.queryspy(threshold=5)
async def test_editing_opens_fine_tune_on_what_was_tuned(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """A profile opened to edit shows everything it was saved with: its
    Fine-tune picks are not hidden in a closed fold."""
    await speaks_marin(async_db_session, hers)

    async def fine_tune(delivery: dict[str, Any]) -> Any:
        hers.sqlmodel_update(Delivery(**delivery).model_dump())
        async_db_session.add(hers)
        await async_db_session.commit()
        html = editor(client, hers, go="delivery")
        return one(html, 'details[data-fold="voice-fine-tune"]')

    calm = styled("support").model_dump()
    assert (await fine_tune(calm | {"pace": "brisk", "accent": "british"})).get(
        "open"
    ) is not None
    assert (await fine_tune(calm | {"extra": "Say Aegis as EE-jis."})).get(
        "open"
    ) is not None
    assert (await fine_tune(calm)).get("open") is None


def _cards(html: str) -> list[str]:
    return [c.get("data-voice-card") for c in select(html, "[data-voice-card]")]


def _ticked(html: str, name: str) -> list[str]:
    return [i.get("value") for i in select(html, f"input[name={name}][checked]")]


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
@pytest.mark.usefixtures("heard")
async def test_the_voice_step_opens_on_who_the_voice_is(
    client: TestClient, hers: VoiceProfile, async_db_session: AsyncSession
) -> None:
    """Opened, the chosen voice is pinned above the search, which is for
    voices like it: its provider and accent."""
    await speaks_marin(async_db_session, hers)

    html = editor(client, hers)

    assert "Marin" in text(one(html, "[data-voice-chosen]"))
    assert "marin" not in _cards(html)  # pinned, not listed again
    assert _ticked(html, "provider") == ["openai"]
    assert _ticked(html, "accent_of") == ["General American"]
    assert not _ticked(html, "gender") and not _ticked(html, "family")
    assert {"cedar", "alloy"} <= set(_cards(html))


# Each step reads the call setup once (as each request does); the
# test takes 2 on purpose, so 3 would be one read too many.
@pytest.mark.queryspy(threshold=3)
@pytest.mark.usefixtures("heard")
async def test_the_filters_narrow_and_a_cleared_one_stays_cleared(
    client: TestClient, hers: VoiceProfile
) -> None:
    men = editor(client, hers, filtered="1", provider="openai", gender="male")
    every = editor(client, hers, filtered="1")  # every filter cleared

    assert "onyx" in _cards(men) and "marin" not in _cards(men)
    assert {"marin", "Kore"} <= set(_cards(every))
    assert not _ticked(every, "gender")


@pytest.mark.usefixtures("served")
@pytest.mark.usefixtures("heard")
async def test_an_accent_the_provider_leaves_no_voice_of_is_let_go(
    client: TestClient, hers: VoiceProfile
) -> None:
    """British ticked on Kokoro, then the provider changed to one with no
    British voice: the accent is no longer offered, so it no longer
    narrows (it would empty the list with nothing ticked to clear)."""
    html = editor(client, hers, filtered="1", provider="mlx_audio", accent_of="British")

    assert "mlx_audio:serena" in _cards(html)


# Each step reads the call setup once (as each request does); the
# test takes 3 on purpose, so 4 would be one read too many.
@pytest.mark.queryspy(threshold=4)
@pytest.mark.usefixtures("heard")
async def test_accents_are_grouped_by_language_and_a_language_takes_them_all(
    client: TestClient, hers: VoiceProfile
) -> None:
    """OpenAI's voices speak two accents; a language ticked takes every
    accent of it."""
    openai = editor(client, hers, filtered="1", provider="openai")
    english = editor(client, hers, filtered="1", provider="openai", language="English")
    british = editor(client, hers, filtered="1", provider="openai", accent_of="British")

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
@pytest.mark.usefixtures("heard")
async def test_the_library_is_one_search_away(
    client: TestClient, hers: VoiceProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Gemini's library runs to thousands: searched and filtered like any
    voice, the first few listed and how many more there are said."""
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

    glasgow = editor(client, hers, filtered="1", accent_of="Glasgow English")
    searched = editor(client, hers, filtered="1", q="amelia")
    gemini = editor(client, hers, filtered="1", provider="gemini")

    assert _cards(glasgow) == _cards(searched) == ["voice_en_gb_amelia"]
    assert len(_cards(gemini)) == 5
    assert "The first 5 of 31" in text(one(gemini, "[data-voice-more]"))


@pytest.mark.usefixtures("heard")
async def test_a_search_that_matches_nothing_says_so(
    client: TestClient, hers: VoiceProfile
) -> None:
    """The chosen voice stays pinned, so the list going empty is said, not
    left looking as if nothing happened."""
    html = editor(client, hers, filtered="1", q="nobody-sounds-like-this")

    assert one(html, "[data-voice-chosen]") and not _cards(html)
    assert "clear a filter" in text(one(html, "[data-voice-none]"))


QWEN = TTS_ORGS[TTSProvider.MLX_AUDIO]


@pytest.mark.usefixtures("served", "heard")
@pytest.mark.parametrize(
    ("provider", "voice", "mark"),
    [
        ("openai", "marin", "/icons/openai"),
        ("gemini", "Kore", None),  # Google's not held: its initial
        # mlx-audio speaks Qwen's voices, Kokoro-FastAPI has no catalog org
        # to hold a mark: its own ships with the app.
        ("mlx_audio", "mlx_audio:serena", f"/icons/{QWEN}"),
        ("local_server", "local_server:af_heart", "/static/marks/kokoro.png"),
    ],
)
async def test_each_voice_shows_its_providers_mark(
    client: TestClient,
    hers: VoiceProfile,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    voice: str,
    mark: str | None,
) -> None:
    """Every voice wears its provider's logo, the catalog's mark the
    Providers page shows; one without a mark shows its initial."""

    async def marks(db: Any, orgs: Any) -> dict[str, str]:
        return {"openai": "iVBORw0KGgo=", QWEN: "iVBORw0KGgo="}

    monkeypatch.setattr(design, "org_icons", marks)
    html = editor(client, hers, filtered="1", provider=provider)

    drawn = [i.get("src") for i in select(html, f'[data-voice-card="{voice}"] img')]
    assert [(mark or "") in src for src in drawn] == [True] * bool(mark)
    chosen = one(html, "[data-voice-chosen] img")  # Alloy's, OpenAI
    assert chosen.get("src").endswith("/icons/openai")


@pytest.mark.usefixtures("heard")
async def test_each_voice_plays_on_the_model_picked(
    client: TestClient, hers: VoiceProfile
) -> None:
    """Listen beside a voice plays it on the model picked below (where that
    model speaks it), not on the voice's own default."""
    html = editor(
        client, hers, filtered="1", provider="gemini", voice="Kore",
        model="gemini-3.8-flash-lite-tts",
    )  # fmt: skip

    puck = one(html, '[data-voice-card="Puck"] [data-speak]').get("data-speak")
    assert puck.endswith("/Puck?model=gemini-3.8-flash-lite-tts")


@pytest.mark.usefixtures("served")
@pytest.mark.queryspy(allow_n_plus_one=True)  # two editors, one after the other
async def test_a_kokoro_voice_offers_blend_rows_and_others_do_not(
    client: TestClient, hers: VoiceProfile
) -> None:
    """A Kokoro voice is mixed on the Voice step: a row per part, its weight
    and a remove, and a "+ Blend" on each other Kokoro voice the filters
    leave; a voice that cannot blend has none of it."""
    blend = "local_server:bf_emma(2)+af_heart"
    html = editor(client, hers, voice=blend, filtered="1", provider="local_server")
    qwen = editor(client, hers, voice="mlx_audio:serena")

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
