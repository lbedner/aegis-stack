"""The Flet Overseer's voice profiles, as the htmx Profiles tab: every
profile at a glance (``/api/v1/voice/design/profiles``), and one opened in
the three-step editor (Voice, Delivery, Review) over the API. The server
sends the editor whole (``design_view``): the voices narrowed, the dials
the model takes, the design as form fields; the editor draws it and asks
again on every pick and filter."""

from typing import Any

import flet as ft
import pytest

pytest.importorskip("app.services.ai.domains.voice", reason="no voice in this stack")

from app.components.frontend.controls import NativeDropdown  # noqa: E402
from app.components.frontend.dashboard.modals.voice_settings import (  # noqa: E402
    designer,
    profiles,
    voice_search,
)
from app.services.ai.domains.voice.delivery import TUNING_NOTE  # noqa: E402
from tests.components.frontend._tree import found  # noqa: E402

MARIN = {
    "id": "marin",
    "name": "Marin",
    "provider": "openai",
    "provider_name": "OpenAI",
    "gender": "female",
    "tone": "Warm",
    "family": "warm",
    "accent": "General American",
    "language": "English",
    "detail": "Warm · female · General American · OpenAI",
    "description": "",
}
CEDAR = MARIN | {"id": "cedar", "name": "Cedar", "gender": "male"}


def _option(name: str, value: str, checked: bool = False, indent: bool = False) -> dict:
    return {
        "name": name,
        "value": value,
        "label": value,
        "checked": checked,
        "indent": indent,
    }


VIEW: dict[str, Any] = {
    "profile": {"id": 3, "name": "Hers", "is_active": True},
    "steps": {
        "voice": "Voice",
        "model": "Model",
        "delivery": "Delivery",
        "review": "Review",
    },
    "lands": {s: s for s in ("voice", "model", "delivery", "review")},
    "around": {
        "voice": (None, "model"),
        "model": ("voice", "delivery"),
        "delivery": ("model", "review"),
        "review": ("delivery", None),
    },
    "spoken_on": "",
    "chosen": MARIN,
    "find": {
        "q": "",
        "filters": {
            "provider": ["openai"],
            "gender": [],
            "family": [],
            "language": [],
            "accent_of": ["General American"],
        },
        "options": {
            "provider": [_option("provider", "openai", True)],
            "gender": [_option("gender", "female"), _option("gender", "male")],
            "family": [_option("family", "warm")],
            "accent": [
                _option("language", "English"),
                _option("accent_of", "General American", True, indent=True),
            ],
        },
        "cards": [CEDAR],
        "matched": 40,
        "limit": 50,
    },
    "locked": [
        {
            "provider": "gemini",
            "provider_name": "Gemini",
            "voices": 30,
            "needs": "GOOGLE_API_KEY missing",
        }
    ],
    "logos": {},
    "styles": {
        "": {"label": "Plain", "sounds": "No style; just the dials", "dials": {}},
        "calm": {
            "label": "Calm and warm",
            "sounds": "Calm; friendly",
            "dials": {"pace": "slow", "energy": "low", "emotion": "warm"},
        },
    },
    "dials": {"pace": {"slow": "Slow", "natural": "Natural"}},
    "writes": {"either": "Either", "british": "British"},
    "steers_accent": True,
    "voice": "marin",
    "model": "gpt-realtime-2.1-mini",
    "models": [
        {
            "id": "gpt-realtime-2.1-mini",
            "name": "GPT Realtime mini",
            "instructions": True,
            "facts": "follows delivery · 0.25–1.5× · $0.02/min",
        },
        {
            "id": "tts-1",
            "name": "TTS-1",
            "instructions": False,
            "facts": "ignores delivery · 0.25–4× · $0.01/min",
        },
    ],
    "ignores": "",
    "delivery": {
        "style": "calm",
        "pace": "slow",
        "energy": "low",
        "emotion": "warm",
        "accent": "none",
        "writes": "either",
        "extra": None,
    },
    "speed": 1.0,
    "speed_range": [0.25, 1.5],
    "speed_span": "0.25–1.5×",
    "tuned": False,
    "tuning_note": TUNING_NOTE,
    "instructions": "Voice Affect: Calm.",
    "form": {"voice": "marin", "style": "calm", "pace": "slow", "was_style": "calm"},
}


def _editor(view: dict[str, Any] = VIEW) -> designer.VoiceEditor:
    editor = designer.VoiceEditor(3, back=lambda: None)
    editor._view = view
    return editor


def test_the_view_here_is_one_the_server_sends() -> None:
    design = pytest.importorskip(
        "app.services.ai.domains.voice.design", reason="no database to design in"
    )
    design.DesignView.model_validate(VIEW)


def test_a_pick_or_a_filter_is_the_query_the_server_reads() -> None:
    query = _editor()._query(pace="natural", gender=["male"])

    assert query["voice"] == "marin" and query["pace"] == "natural"
    assert query["was_style"] == "calm"  # a style kept, so the dials stay as picked
    assert query["gender"] == ["male"] and query["provider"] == ["openai"]
    assert query["filtered"] == "1"  # so a cleared filter stays cleared


def test_the_accent_dropdown_is_grouped_by_language() -> None:
    choices = voice_search.accent_choices(VIEW["find"]["options"]["accent"])

    assert list(choices.values()) == ["Any", "English (all)", "    General American"]
    assert voice_search.accent_picked("language:English") == {
        "language": ["English"],
        "accent_of": [],
    }
    assert voice_search.accent_picked("") == {"language": [], "accent_of": []}


async def test_save_posts_the_design_to_its_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    posted: list[tuple[str, Any]] = []

    class Api:
        async def post(self, path: str, json: Any = None) -> Any:
            posted.append((path, json))
            return VIEW

    editor = _editor()
    monkeypatch.setattr(editor, "_api", Api)
    back: list[bool] = []
    editor._back = lambda: back.append(True)

    await editor._save()

    assert back == [True]  # back to the profiles
    path, body = posted[0]
    assert path == "/api/v1/voice/design?profile=3"
    assert body["voice"] == "marin" and body["delivery"]["style"] == "calm"


def test_the_editor_walks_the_steps_it_is_sent() -> None:
    editor = _editor()
    shown: list[str] = []
    editor._show = lambda view: shown.append(editor._step)  # type: ignore[method-assign]

    editor._go("delivery")
    editor._go("review")

    assert shown == ["delivery", "review"]


def test_a_profile_row_is_the_htmx_tabs_and_says_why_it_cannot_be_picked() -> None:
    row = {
        "id": 3,
        "name": "Heart",
        "voice": "Heart",
        "kind": "Kokoro",
        "model": "Kokoro",
        "engine": "Kokoro-FastAPI",
        "local": True,
        "delivery": "Plain",
        "speed": "1×",
        "cost": "free",
        "state": "Mac only",
        "tone": "",
        "note": "SPEECH_BASE_URL missing",
        "active": False,
        "usable": False,
        "picks": False,
    }
    cells = profiles.VoiceProfiles()._cells(row)

    assert [c for c in cells if isinstance(c, str)] == [
        "Heart",
        "Heart (Kokoro)",
        "Kokoro",
        "Plain",
        "1×",
        "free",
    ]
    said, use, *_ = cells[-1].controls
    assert said.value == "Mac only · SPEECH_BASE_URL missing" and said.visible
    assert not use.visible


def test_the_voice_step_pins_the_chosen_and_draws_the_search() -> None:
    who = _editor()._who()

    assert [r.value for r in found(who, ft.Radio)] == ["marin", "cedar"]
    assert [d.value for d in found(who, ft.Dropdown)][:4] == [
        "openai",
        "",
        "",
        "accent_of:General American",
    ]
    said = [t.value for t in found(who, ft.Text) if t.visible]
    assert any("The first 1 of 40" in (v or "") for v in said)


def test_the_delivery_step_says_who_was_picked() -> None:
    chosen = next(c for c in _editor()._how().controls if c.data == "chosen")

    assert chosen.controls[1].value == "Marin"


def test_delivery_on_a_model_that_ignores_it_is_off_and_says_which_would_follow() -> (
    None
):
    said = "TTS-1 ignores delivery: pick GPT Realtime mini to use these"
    how = _editor(VIEW | {"ignores": said})._how()

    ignores = next(c for c in how.controls if c.data == "ignores")
    writes = next(d for d in found(how, NativeDropdown) if d.label == "Writes")

    assert (ignores.visible, ignores.value) == (True, said)
    assert all(g.disabled for g in found(how, ft.RadioGroup))
    assert not any(f.visible for f in found(how, ft.TextField))
    assert not writes.disabled  # how she words things holds on any model


def test_every_step_plays_the_design_as_chosen_so_far() -> None:
    editor = _editor()

    for step in (editor._who(), editor._how()):
        assert [c for c in found(step, ft.IconButton) if c.data == "hear"]


def test_a_voice_one_model_says_is_spoken_on_it_without_a_choice() -> None:
    said = "Spoken on Qwen3-TTS 1.7B Base · ignores delivery"
    alone = VIEW | {
        "steps": {"voice": "Voice", "delivery": "Delivery", "review": "Review"},
        "lands": VIEW["lands"] | {"model": "delivery"},
        "around": {"voice": (None, "delivery"), "delivery": ("voice", "review")},
        "spoken_on": said,
    }
    editor = _editor(alone)
    editor._step = "model"

    editor._show(alone)
    spoken = [t for t in found(editor._who(), ft.Text) if t.data == "spoken_on"]

    assert editor._step == "delivery"  # where the server says it lands
    assert [(t.value, t.visible) for t in spoken] == [(said, True)]


def test_the_model_step_lists_each_model_with_its_facts() -> None:
    facts = [t.value for t in found(_editor()._model(), ft.Text) if t.data == "facts"]

    assert facts == [m["facts"] for m in VIEW["models"]]


def test_speed_is_offered_only_where_the_model_takes_one() -> None:
    assert found(_editor()._how(), ft.Slider)
    assert not found(_editor(VIEW | {"speed_range": None})._how(), ft.Slider)


def test_fine_tune_stays_open_as_the_editor_redraws() -> None:
    editor = _editor()

    def tile() -> Any:
        return found(editor._how(), ft.ExpansionTile)[0]

    assert tile().initially_expanded is False
    tile().on_change(type("Event", (), {"data": "true"})())

    assert tile().initially_expanded is True  # a pick redraws it open


async def test_editing_opens_fine_tune_on_what_was_tuned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Api:
        async def get(self, path: str) -> Any:
            return VIEW | {"tuned": True}

    editor = designer.VoiceEditor(3, back=lambda: None)
    monkeypatch.setattr(editor, "_api", Api)
    monkeypatch.setattr(editor, "_show", lambda view: setattr(editor, "_view", view))

    await editor.load({})

    assert found(editor._how(), ft.ExpansionTile)[0].initially_expanded is True


def test_each_voice_wears_its_providers_mark() -> None:
    from app.components.frontend.controls.provider_icon import ProviderIcon

    editor = _editor(
        VIEW | {"logos": {"openai": {"org": "openai", "icon": "iVBORw0KGgo="}}}
    )

    marks = found(editor._who(), ProviderIcon)
    assert len(marks) == 2  # the chosen one and the one listed


def test_each_voice_plays_on_the_model_picked(monkeypatch: pytest.MonkeyPatch) -> None:
    played: list[str] = []
    monkeypatch.setattr(designer, "play", lambda page, held, path: played.append(path))
    editor = _editor()

    buttons = [b for b in found(editor._who(), ft.IconButton) if b.data != "hear"]
    buttons[-1].on_click(None)  # Cedar's Listen

    assert played == ["/api/v1/voice/preview/cedar?model=gpt-realtime-2.1-mini"]
