"""How a voice says things, built from premade choices: a style to start
from, then its pace, energy, emotion and accent, and anything extra, put
together as the delivery instructions a speech model takes (OpenAI's
voices read the "Voice Affect / Tone / Pacing" form as instructions;
Gemini takes the same words as the line's ``speech_metadata`` style).

What each choice says is a row (``models/voice/delivery``): a dial's
table holds its choices' text, ``voice_style`` the styles. A new table
starts with the seeds here; after that the rows are the text, loaded
where the voice is read (``use``, from ``profiles``); the form they are
put in is lines (``delivery_*``, ``lines``). A voice profile keeps its
choices as keys into those tables, riding on the settings as choices
(``voiced``), put together where the model that speaks them is settled
(``spoken_by``). How she words things (``writes``) is not said to the speech model: it is told
to the model that writes what she says, on a call (``wording``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from pydantic import BaseModel, ConfigDict, model_validator

from app.services.ai.domains.voice.held import Held
from app.services.ai.domains.voice.lines import line

if TYPE_CHECKING:
    from app.services.ai.models.voice.profile import VoiceProfile

# How she words things, as the model that writes her words is told it.
_WORDING = (
    "## HOW YOU WORD THINGS\n\nUse {0} English: {0} vocabulary, idiom and "
    "spelling, the way a person there says it. Money stays in its own "
    'currency: dollars are said as dollars, "nineteen dollars twenty", '
    "never as pounds."
)
# Each dial's choices a new table starts with: its key, and what it tells
# the model (none: the model's own, or, for Writes, left to that model).
SEEDED_DIALS: dict[str, dict[str, str | None]] = {
    "pace": {
        "slow": "Slow and unhurried, with natural pauses",
        "natural": "Natural and conversational",
        "brisk": "Brisk and efficient, no filler",
    },
    "energy": {
        "low": "Low-key and relaxed",
        "medium": "Engaged and even",
        "high": "Lively and animated",
    },
    "emotion": {
        "neutral": "Neutral and composed",
        "warm": "Warm and caring",
        "upbeat": "Upbeat and positive",
        "serious": "Serious and measured",
    },
    "accent": {
        "none": None,
        "american": "General American",
        "british": "Standard British",
        "australian": "Australian",
    },
    "writes": {
        "either": None,
        "american": _WORDING.format("American"),
        "british": _WORDING.format("British"),
    },
}
DIAL_NAMES = tuple(SEEDED_DIALS)
# The locale each accent is spoken in (BCP-47), for a live model that holds
# an accent only with its locale set: Gemini Live conditions a prebuilt
# voice on en-US otherwise, over an accent its instructions ask for.
SEEDED_LOCALES: dict[str, str] = {
    "american": "en-US",
    "british": "en-GB",
    "australian": "en-AU",
}
# The editors' notes on the dials, in both front ends.
TUNING_NOTE = (
    "the voice dials are loose hints, accents most of all; Writes is for her words"
)
# How a model takes her delivery, where it is not a style's
# (``call_setup.speaker``).
FOLLOWS, IGNORED = "Follows", "Ignored by this model"
# Whether a model takes her delivery, as its facts say (``design``).
TAKES, IGNORES = "follows delivery", "ignores delivery"


class Style(BaseModel):
    """A premade starting point: how it sounds, and where it sets the dials."""

    model_config = ConfigDict(frozen=True, from_attributes=True)

    label: str
    affect: str
    tone: str
    pace: str
    energy: str
    emotion: str

    @property
    def dials(self) -> dict[str, str]:
        """Where it sets the dials."""
        return {"pace": self.pace, "energy": self.energy, "emotion": self.emotion}


SEEDED_STYLES = {
    "calm": Style(
        label="Calm and warm",
        affect="Calm, warm and reassuring",
        tone="Friendly and unhurried",
        pace="slow",
        energy="low",
        emotion="warm",
    ),
    "professional": Style(
        label="Brisk and professional",
        affect="Composed and capable",
        tone="Clear and direct",
        pace="brisk",
        energy="medium",
        emotion="neutral",
    ),
    "cheerful": Style(
        label="Cheerful",
        affect="Bright and welcoming",
        tone="Upbeat and encouraging",
        pace="natural",
        energy="high",
        emotion="upbeat",
    ),
    "storyteller": Style(
        label="Storyteller",
        affect="Rich and engaging",
        tone="Expressive, drawing the listener in",
        pace="natural",
        energy="medium",
        emotion="warm",
    ),
    "support": Style(
        label="Empathetic support",
        affect="Gentle and patient",
        tone="Understanding, never rushed",
        pace="slow",
        energy="low",
        emotion="warm",
    ),
    "newsreader": Style(
        label="Newsreader",
        affect="Authoritative and polished",
        tone="Neutral and precise",
        pace="natural",
        energy="medium",
        emotion="serious",
    ),
}


# Each dial's choices, by key, as what each tells the model; the styles on
# offer, by key; each accent's locale. The rows once loaded (``use``).
DIALS: Held[dict[str, str | None]] = Held(SEEDED_DIALS)
STYLES: Held[Style] = Held(SEEDED_STYLES)
_locales: Held[str] = Held(SEEDED_LOCALES)


def use(
    dials: dict[str, dict[str, str | None]],
    styles: dict[str, Style],
    locales: dict[str, str],
) -> None:
    """The rows as what each choice says, from the next thing said."""
    DIALS.use(dials)
    STYLES.use(styles)
    _locales.use(locales)


class Delivery(BaseModel):
    """The choices: a style (or none), each dial, and anything extra."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    style: str | None = None
    pace: str = "natural"
    energy: str = "medium"
    emotion: str = "neutral"
    accent: str = "none"
    writes: str = "either"
    extra: str | None = None

    @model_validator(mode="after")
    def _on_offer(self) -> Self:
        if self.style is not None and self.style not in STYLES:
            raise ValueError(f"No style called {self.style}")
        for dial, choices in DIALS.items():
            if getattr(self, dial) not in choices:
                raise ValueError(f"{dial.title()}: pick one of {', '.join(choices)}")
        return self


def styled(style: str) -> Delivery:
    """A style's choices, its dials where it sets them."""
    return Delivery(style=style, **STYLES[style].dials)


def tuned(delivery: Delivery) -> bool:
    """Whether Fine-tune holds anything the style does not set: a dial off
    the style's (or Plain's) setting, or anything extra."""
    start = styled(delivery.style) if delivery.style else Delivery()
    off = any(getattr(delivery, dial) != getattr(start, dial) for dial in DIAL_NAMES)
    return off or bool((delivery.extra or "").strip())


def spoken_dials(accent: bool) -> tuple[str, ...]:
    """The dials the speech model is told, in the order told: every one but
    Writes (told to the model that writes her words, ``wording``), and the
    accent only where the model steers it (``accent``)."""
    return tuple(d for d in DIAL_NAMES if d != "writes" and (d != "accent" or accent))


def compose(delivery: Delivery, accent: bool = True) -> str:
    """The choices as delivery instructions: the style's affect and tone,
    each dial, the accent where one is picked (and the model steers it:
    ``accent``), then anything extra."""
    told = []
    if (preset := STYLES.get(delivery.style or "")) is not None:
        told += [
            line("delivery_affect", text=preset.affect),
            line("delivery_tone", text=preset.tone),
        ]
    told += [
        line(f"delivery_{dial}", text=text)
        for dial in spoken_dials(accent)
        if (text := DIALS[dial].get(getattr(delivery, dial)))
    ]
    said = "\n".join(told)
    extra = (delivery.extra or "").strip()
    return f"{said}\n\n{extra}" if extra else said


def riding(settings: Any) -> Delivery | None:
    """The choices settings sounding as a voice carry (``TTS_DELIVERY``);
    None for a voice written by hand."""
    picked = getattr(settings, "TTS_DELIVERY", None)
    return Delivery(**picked) if picked else None


def wording(settings: Any) -> str | None:
    """What the model that writes her words is told of how she words them,
    by her choices (``riding``); None when it is left to it."""
    picked = riding(settings)
    return DIALS["writes"].get(picked.writes) if picked else None


def of(profile: VoiceProfile) -> Delivery | None:
    """A profile's choices; None for one written by hand (no dial picked,
    only its ``extra``)."""
    return opened(profile) if profile.picked else None


def opened(profile: VoiceProfile) -> Delivery:
    """The choices the designer opens a profile on: its own, the defaults
    for any it has not picked (its text written by hand as ``extra``)."""
    return Delivery(
        **{
            field: value
            for field in Delivery.model_fields
            if (value := getattr(profile, field)) is not None
        }
    )


def voiced(picked: Delivery | None, written: str | None) -> dict[str, Any]:
    """The settings a voice's delivery rides on: its choices
    (``TTS_DELIVERY``), else its text written by hand (``TTS_INSTRUCTIONS``)."""
    return {
        "TTS_DELIVERY": picked.model_dump() if picked else None,
        "TTS_INSTRUCTIONS": None if picked else written,
    }


def locale(settings: Any) -> str | None:
    """The locale settings sounding as a voice speak in: its accent's row's
    (``voice_accent.locale``); None where no accent is picked."""
    picked = riding(settings)
    return _locales.get(picked.accent) if picked else None


def spoken_by(settings: Any, steering: list[str]) -> str | None:
    """What a speech model that steers ``steering`` is told by settings
    sounding as a voice (``voiced``): the choices put together, the accent
    line only where it steers one, else the text written by hand. Called
    where the model that speaks is settled: its TTS, or a live call."""
    picked = riding(settings)
    if picked is None:
        return getattr(settings, "TTS_INSTRUCTIONS", None)
    return compose(picked, accent="accent" in steering)
