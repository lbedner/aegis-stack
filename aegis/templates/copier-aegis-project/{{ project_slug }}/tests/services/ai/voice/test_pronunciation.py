"""One pronunciation list for every voice (``spoken``): the
``voice_pronunciation`` rows, which start as the model's seeds and are
edited in the Voices dialog. Read aloud, a term is swapped as a whole word;
on a live call, the list goes into the model's instructions."""

from app.services.ai.domains.voice import spoken
from app.services.ai.domains.voice.models import SpeechRequest
from app.services.ai.domains.voice.spoken import Pronunciation
from app.services.ai.domains.voice.tts import TTSService


def test_a_term_is_said_as_written_whole_word_any_case() -> None:
    said = spoken.pronounced("TRAEFIK routes to Redis; Traefiker is not a term.")

    assert said == "traffic routes to red-iss; Traefiker is not a term."


def test_a_spelling_the_case_rule_cannot_fold_is_left_as_written() -> None:
    """A dotted capital I matches "SQLite" ignoring case, but lowercases to
    two characters: the text is spoken as written, never a failed answer."""
    assert spoken.pronounced("SQLİTE") == "SQLİTE"


def test_a_term_with_marks_in_it_is_still_a_whole_word() -> None:
    spoken.use([Pronunciation(term="C++", say="see plus plus")])

    assert spoken.pronounced("Written in C++, not C++x.") == (
        "Written in see plus plus, not C++x."
    )


def test_the_list_is_the_rows_alone() -> None:
    """Loaded, the rows are the whole list: a seed a row no longer holds
    is said as written, not put back from code."""
    spoken.use(
        [
            Pronunciation(term="redis", say="ree-dis"),
            Pronunciation(term="Illiana", say="ill-ee-ah-na"),
        ]
    )

    assert [p.term for p in spoken.pronunciation_list()] == ["Illiana", "redis"]
    assert spoken.pronounced("Redis, Illiana, Traefik") == (
        "ree-dis, ill-ee-ah-na, Traefik"
    )


def test_a_call_is_told_the_list() -> None:
    told = spoken.pronunciation_instructions()

    assert told.startswith("Pronunciation")
    assert 'Say "Traefik" as "traffic".' in told


def test_every_voice_says_the_list() -> None:
    """Read aloud, the meeting bot, a preview: each reaches the speech
    service, which says the text the list's way."""
    asked = TTSService()._configured(SpeechRequest(text="Behind Traefik."))

    assert asked.text == "Behind traffic."
