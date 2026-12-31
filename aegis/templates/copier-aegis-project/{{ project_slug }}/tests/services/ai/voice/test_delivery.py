"""How a voice says things (``delivery``): premade choices, each a row
(a table per dial, ``voice_style`` for the styles), composed into the
delivery instructions a speech model takes."""

from types import SimpleNamespace

import pytest

from app.services.ai.domains.voice import delivery
from app.services.ai.domains.voice.catalog import steers
from app.services.ai.domains.voice.delivery import (
    DIALS,
    Delivery,
    compose,
    spoken_by,
    styled,
    wording,
)

PLAIN = [
    "Pacing: Natural and conversational.",
    "Energy: Engaged and even.",
    "Emotion: Neutral and composed.",
]


@pytest.mark.parametrize(
    ("picked", "told"),
    [
        (Delivery(), PLAIN),
        # With no style, only the dials are said.
        (
            Delivery(pace="brisk"),
            ["Pacing: Brisk and efficient, no filler.", *PLAIN[1:]],
        ),
        # How she words things is for the model that writes what she says;
        # the speech model only says it.
        (Delivery(writes="british"), PLAIN),
        # A style fills in the dials it names; her own words come last.
        (
            styled("calm").model_copy(
                update={"accent": "british", "extra": "Say Aegis as EE-jis."}
            ),
            [
                "Voice Affect: Calm, warm and reassuring.",
                "Tone: Friendly and unhurried.",
                "Pacing: Slow and unhurried, with natural pauses.",
                "Energy: Low-key and relaxed.",
                "Emotion: Warm and caring.",
                "Accent: Standard British.",
                "",
                "Say Aegis as EE-jis.",
            ],
        ),
    ],
    ids=["nothing picked", "a dial", "her wording", "a style"],
)
def test_the_choices_become_the_instructions(picked: Delivery, told: list[str]) -> None:
    assert compose(picked).splitlines() == told


def test_a_choice_not_on_offer_is_refused() -> None:
    with pytest.raises(ValueError):
        Delivery(pace="glacial")


@pytest.mark.parametrize(
    ("choices", "told"),
    [
        ({"writes": "american"}, DIALS["writes"]["american"]),
        ({"writes": "british"}, DIALS["writes"]["british"]),
        ({"writes": "either"}, None),
        ({}, None),
        (None, None),
    ],
)
def test_the_writer_is_told_how_she_words_things_where_picked(
    choices: dict[str, str] | None, told: str | None
) -> None:
    assert wording(SimpleNamespace(TTS_DELIVERY=choices)) == told


@pytest.mark.parametrize(
    ("steering", "accented"),
    [
        (steers("gpt-4o-mini-tts"), True),
        (steers("gemini-3.8-flash-tts"), False),
        # A live model says what it takes itself (``LiveEngine.steers``).
        (["accent"], True),
        ([], False),
    ],
)
def test_the_accent_is_said_only_to_a_model_that_steers_one(
    steering: list[str], accented: bool
) -> None:
    """Settled where the model is: a British voice switched onto a model
    that takes no accent is not told one, and a live model that does is."""
    british = Delivery(accent="british").model_dump()
    told = spoken_by(SimpleNamespace(TTS_DELIVERY=british), steering) or ""

    assert ("Accent: Standard British." in told) is accented


def test_every_seeded_accent_has_its_locale() -> None:
    """An accent without one would leave a live model on its own (en-US)."""
    seeded = delivery.SEEDED_DIALS["accent"]
    assert set(delivery.SEEDED_LOCALES) == {key for key, said in seeded.items() if said}


def test_every_seeded_writes_rule_names_dollars_without_digits() -> None:
    """Every seeded Writes wording keeps dollar amounts in dollars and carries
    no digits (which a voice model would read one at a time)."""
    seeded = {
        key: said for key, said in delivery.SEEDED_DIALS["writes"].items() if said
    }
    assert seeded
    for key, said in seeded.items():
        assert "dollars" in said, key
        assert not any(ch.isdigit() for ch in said), key
