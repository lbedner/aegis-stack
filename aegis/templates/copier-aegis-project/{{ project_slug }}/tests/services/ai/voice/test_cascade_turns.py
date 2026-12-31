"""A cascade call's ear (``cascade.turns``): Silero hears speech window by
window, and at each pause Smart Turn judges whether the caller is done.
Both models are stood in for here; the features Smart Turn reads are
checked against ``transformers``' own (values captured from it)."""

from collections.abc import Iterator
from pathlib import Path

import httpx
import numpy as np
import pytest

from app.services.ai.domains.voice.cascade import features, turns
from app.services.ai.domains.voice.cascade.turns import Listener
from tests._cascade import (
    LOUD,
    QUIET,
    pause,
    said,
    speech,
    windows,
    windows_for,
)


def test_a_finished_turn_is_heard_whole_from_just_before_it_began() -> None:
    """Its audio starts a moment before the first window heard as speech,
    so the first syllable is not cut."""
    judged: list[int] = []

    def done(audio: np.ndarray) -> float:
        judged.append(len(audio))
        return 0.9

    ear = Listener(vad=speech, done=done)
    quiet = windows(*[QUIET] * 5 * windows_for(turns.PREROLL_MS))
    heard = ear.hear(quiet + said() + pause())

    assert [h.kind for h in heard] == ["start", "end"]
    assert len(judged) == 1
    kept, sent = (
        np.frombuffer(pcm, "<i2").astype(int)
        for pcm in (heard[1].audio, quiet + said() + pause())
    )
    assert abs(kept - sent[-len(kept) :]).max() <= 1  # rounded
    before = (len(kept) - len(said() + pause()) // 2) / turns.WINDOW
    assert before == pytest.approx(windows_for(turns.PREROLL_MS), abs=1)


def test_a_pause_mid_thought_waits_for_more() -> None:
    """Smart Turn says not done: the turn goes on through the pause, and is
    judged again at the next one."""
    verdicts = iter([0.1, 0.9])
    ear = Listener(vad=speech, done=lambda audio: next(verdicts))
    quiet = pause()

    first = ear.hear(said() + quiet)
    second = ear.hear(windows(LOUD) + quiet)

    assert [h.kind for h in first] == ["start"]
    assert [h.kind for h in second] == ["end"]
    assert len(second[0].audio) > 2 * len(quiet)


def test_a_long_enough_silence_ends_the_turn_whatever_smart_turn_says() -> None:
    ear = Listener(vad=speech, done=lambda audio: 0.0)

    heard = ear.hear(said() + windows(*[QUIET] * windows_for(turns.GIVE_UP_MS)))

    assert [h.kind for h in heard] == ["start", "end"]


def test_audio_in_pieces_of_any_size_is_heard_the_same() -> None:
    """The page sends frames that are not Silero's window: the rest waits
    for the next piece."""
    audio = windows(QUIET) + said() + pause()
    ear = Listener(vad=speech, done=lambda audio: 0.9)

    heard = [h for i in range(0, len(audio), 333) for h in ear.hear(audio[i : i + 333])]

    assert [h.kind for h in heard] == ["start", "end"]
    assert ear.hear(b"") == []


def test_a_click_is_no_turn() -> None:
    """A window or a few heard as speech (a tap, a click, a breath) was a
    half-second turn, and the hearing model made "Yeah." of it
    (2026-11-21): a turn starts only once speech has lasted MIN_SPEECH_MS."""
    ear = Listener(vad=speech, done=lambda audio: pytest.fail("judged a click"))
    short = windows_for(turns.MIN_SPEECH_MS) - 1

    assert ear.hear(windows(*[LOUD] * short) + pause() * 3) == []
    assert [h.kind for h in ear.hear(said())] == ["start"]


def test_silence_alone_is_no_turn() -> None:
    ear = Listener(vad=speech, done=lambda audio: pytest.fail("judged nothing"))
    assert ear.hear(windows(*[QUIET] * 40)) == []


def test_the_features_are_whispers() -> None:
    """Two seconds of a 440 Hz tone, as ``WhisperFeatureExtractor(
    chunk_length=8)`` makes them (normalised, padded to 8 s)."""
    t = np.arange(16_000 * 2) / 16_000
    spec = features.log_mel((0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32))

    assert spec.shape == (80, 800) and spec.dtype == np.float32
    for (mel, frame), value in {
        (0, 0): 1.20905,
        (10, 50): 1.57451,
        (13, 100): -0.33602,
        (5, 700): -0.33602,
    }.items():
        assert spec[mel, frame] == pytest.approx(value, abs=1e-4)
    assert spec.mean() == pytest.approx(-0.30882, abs=1e-4)


def test_a_model_file_already_fetched_is_not_fetched_again(tmp_path: Path) -> None:
    (tmp_path / "silero_vad.onnx").write_bytes(b"kept")

    assert turns.fetched(turns.SILERO, tmp_path).read_bytes() == b"kept"


def test_a_download_cut_off_leaves_no_half_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class CutOff(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            yield b"half"
            raise httpx.ReadError("the network went")

    client = httpx.Client(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=CutOff()))
    )
    monkeypatch.setattr(turns.httpx, "stream", client.stream)

    with pytest.raises(httpx.ReadError):
        turns.fetched(turns.SILERO, tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_the_image_is_built_with_every_model_a_call_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new container's first call downloaded them, so it was silent with
    no network."""
    got: list[str] = []
    monkeypatch.setattr(turns, "fetched", lambda url, folder: got.append(url))

    turns.fetch_models(tmp_path)

    assert got == [turns.SILERO, turns.SMART_TURN]
    built = (Path(__file__).parents[4] / "Dockerfile").read_text()
    assert "turns.fetch_models(" in built
    assert f"/root/{turns.CACHE.relative_to(Path.home())}/" in built
