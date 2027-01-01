"""The agent's card in a call (``card``): what its camera shows and the
voice its microphone carries. The page half runs in the browser
container, so those tests skip where none is up."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import io
from itertools import combinations, count
import math
import struct
import time
from typing import Any
import wave

from playwright.async_api import Page
import pytest

from app.components.runner.models import ASKED, CLAIMED, DONE, FAILED
from app.core.appearance import PALETTE
from app.services.meetings.domains.bot import card
from app.services.meetings.domains.bot.meet import BROWSER_ARGS
from app.services.meetings.models import (
    IN_THE_APP,
    MOST_STEPS,
    Going,
    TilePage,
)
from tests._browser import live_browser
from tests._meetings import FakeCall

_ids = count(1)


def _going(status: str, runner: str | None = None, **asked: str | None) -> Going:
    """A run not yet done, as the card reads it."""
    who = {"action": "agent", "speaker": "Dana", "text": "Can it ship?"} | asked
    run = next(_ids)
    return Going(id=run, moment=run, status=status, runner=runner, **who)


def _hers(text: str, status: str = CLAIMED, result: str | None = None) -> Going:
    """A line put to her, answered in the app."""
    return _going(status, IN_THE_APP, text=text, result=result)


def _answered(asked: Going, result: str) -> Going:
    return asked.model_copy(update={"status": DONE, "result": result})


def test_the_status_says_what_the_bot_is_doing() -> None:
    asked, claimed = _going(ASKED), _going(CLAIMED, "laptop")

    assert card.status_of(captions=True, going=[]) == card.LISTENING
    assert card.status_of(captions=False, going=[]) == card.NO_CAPTIONS
    assert card.status_of(captions=True, going=[asked]) == card.QUESTION_HEARD
    assert card.status_of(captions=False, going=[asked, claimed]) == card.ANSWERING


def _card() -> tuple[FakeCall, card.Card]:
    call = FakeCall([])
    return call, card.Card(call, captions=True, name="Notes")


@pytest.mark.parametrize(
    ("said", "question"),
    [
        ("Uh, hey, Notes, how many workers are there?", "How many workers are there?"),
        (
            "Notes, are there any errors in the last hour?",
            "Are there any errors in the last hour?",
        ),
        ("Is the build green, Notes?", "Is the build green?"),
        ("Yeah, go ahead.", "Go ahead."),  # said back: its fillers off
        ("Can the CSV export ship?", "Can the CSV export ship?"),
        # Captions mark a pause on a filler mid-question, and end it on a ".".
        (
            "Are there any, uh? Errors in the last hour.",
            "Are there any errors in the last hour?",
        ),
        ("Notes, how many, um, workers are up?", "How many workers are up?"),
        # Asks nothing: no question mark.
        ("Tell me about the scheduler.", "Tell me about the scheduler."),
    ],
)
def test_a_question_shows_as_put_without_her_name_or_fillers(
    said: str, question: str
) -> None:
    """The card shows what was asked, not how it was said to her or how
    captions marked its pauses: no name, no fillers, a question mark on a
    question. Done on the text, at once: no model is asked."""
    assert card.put_to(said, "Notes") == question


@pytest.mark.parametrize(
    ("answer", "verdict", "detail"),
    [
        (
            "Let me check the current worker status so I can answer accurately. "
            "Yes, the workers are up and running. They're in a warning state. More.",
            "Yes, the workers are up and running.",
            "They're in a warning state.",
        ),
        ("Sure, I'll keep it tight. One worker, running.", "One worker, running.", ""),
        ("Let me look that up.", "Let me look that up.", ""),  # nothing else said
        ("", "", ""),
    ],
)
def test_her_answer_in_brief_is_its_first_real_sentence_and_the_next(
    answer: str, verdict: str, detail: str
) -> None:
    """What she says before an answer ("Let me check...", "Sure, ...") is not
    it: the card shows the first sentence that is, and one more."""
    assert card.brief(answer) == (verdict, detail)


async def test_the_card_is_about_one_request_and_the_rest_are_pills() -> None:
    """One request is the card's (the one she is saying, else answering,
    else hearing, else waiting); the others in flight are up next, and her
    last answers are earlier, each a pill."""
    call, shown = _card()
    hers = _hers("Notes, is Redis up?")
    queued = _going(ASKED, text="Notes, how many workers are there?")
    done = _hers("Notes, any errors?", DONE, "Yes, 60.")
    failed = _hers("Notes, how does it work?", FAILED, "x")

    small_talk = _hers("Notes, can you hear me?", DONE, "Yes.")
    for looked in (done, failed):  # each looked something up
        shown.heard("Reading the logs", looked.moment)
    shown.heard("Checking what is wrong now", hers.moment)
    shown.heard("Reading the logs", hers.moment)
    await shown.update([hers, queued], set(), [small_talk, done, failed])

    assert call.cards[-1] == {
        "status": card.ANSWERING,
        "focus": {
            "question": "Is Redis up?",
            "status": "answering",
            "step": "Reading the logs",
            "steps": 2,
            "verdict": None,
            "detail": None,
            "voice": None,
            "working": True,
            "card": None,
        },
        # Earlier: what she looked something up for; a mic check is not.
        "pills": [
            {"question": "How many workers are there?", "mark": card.NEXT},
            {"question": "Any errors?", "mark": card.ANSWERED},
            {"question": "How does it work?", "mark": card.FAILED_PILL},
        ],
        "page": None,
    }


async def test_her_answer_is_the_card_while_she_says_it_then_she_is_idle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Her answer is done before she has said it: the card shows it in brief,
    her steps gone, until it has played; then the card is the agent's."""
    monkeypatch.setattr(card, "LINGER_SECONDS", 0.0)
    call, shown = _card()
    hers = _hers("Notes, is Redis up?")
    said = _answered(hers, "Let me look. Redis is up. No restarts.")
    shown.heard("Checking what is wrong now", hers.moment)
    await shown.update([hers], set(), [])

    await shown.update([], {hers.moment}, [said])
    saying = call.cards[-1]["focus"]
    await shown.update([], set(), [said])

    assert saying["status"] == card.SAYING and saying["step"] is None
    assert (saying["verdict"], saying["detail"]) == ("Redis is up.", "No restarts.")
    assert call.cards[-1] == {
        "status": card.LISTENING,
        "focus": None,
        "pills": [],
        "page": None,
    }
    assert shown.steps == {}


async def test_a_card_she_draws_is_the_cards_while_she_answers_and_says_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A card she draws for a question shows on her tile in place of her
    answer's brief, from when it is drawn until the answer is said; one
    drawn again replaces it, and another question's is not this one's."""
    monkeypatch.setattr(card, "LINGER_SECONDS", 0.0)
    call, shown = _card()
    hers = _hers("Notes, top three tickets?")
    other = _going(ASKED, text="Notes, any errors?")
    said = _answered(hers, "These three.")

    shown.drew("card-1", hers.moment)
    shown.drew("card-2", hers.moment)
    await shown.update([hers, other], set(), [])
    answering = call.cards[-1]["focus"]
    await shown.update([other], {hers.moment}, [said])
    saying = call.cards[-1]["focus"]
    await shown.update([], set(), [said])

    assert answering["card"] == saying["card"] == "card-2"
    assert shown.drawn == {}


async def test_her_answer_stays_up_a_while_even_once_said() -> None:
    """Live, she says most of her answer as she makes it: by the time it is
    back it may have played already. Its brief stays up a while all the
    same (``LINGER_SECONDS``), until something else is asked."""
    call, shown = _card()
    hers = _hers("Notes, any errors?")
    done = _answered(hers, "Yes, 60. All one job.")
    shown.heard("Looking through the errors", hers.moment)
    await shown.update([hers], set(), [])

    await shown.update([], set(), [done])  # back, and already played
    lingering = call.cards[-1]["focus"]
    await shown.update([], set(), [done], hearing=[("Dana", "Hey Notes, and who")])
    asked = call.cards[-1]

    assert lingering["verdict"] == "Yes, 60." and lingering["status"] == card.SAYING
    assert asked["focus"]["status"] == card.HEARING
    assert asked["pills"] == [{"question": "Any errors?", "mark": card.ANSWERED}]


async def test_what_she_says_while_she_works_shows_under_the_question() -> None:
    """Live, she says what she is doing before her answer is back ("Let me
    check the recent system logs"): her own words, as Meet captions them,
    show under the question until her answer replaces them. Words of hers
    from before it was asked do not."""
    call, shown = _card()
    now = asyncio.get_running_loop().time
    hers = _hers("Notes, any errors?")
    earlier = (now() - 60, "Redis looks healthy.")

    await shown.update([hers], set(), [], her=earlier)
    before = call.cards[-1]["focus"]["voice"]
    said = "Redis looks healthy. Let me check the recent system logs so I can answer."
    await shown.update([hers], set(), [], her=(now() + 1, said))

    assert before is None
    assert call.cards[-1]["focus"]["voice"] == (
        "Let me check the recent system logs so I can answer."
    )


async def test_a_line_for_her_is_the_card_as_it_is_heard() -> None:
    """A line put to her is the card's while it is still being said, before
    it is a request."""
    call, shown = _card()

    await shown.update([], set(), [], hearing=[("Dana", "Hey Notes, who owns")])

    assert call.cards[-1]["status"] == card.QUESTION_HEARD
    assert call.cards[-1]["focus"]["question"] == "Who owns"
    assert call.cards[-1]["focus"]["status"] == card.HEARING


@pytest.mark.parametrize("said", ["Hey, Notes.", "Thanks, Notes.", "Notes, stop."])
async def test_a_line_that_asks_her_nothing_is_not_a_question_heard(said: str) -> None:
    """Her name alone ("Hey Notes"), thanks or a stop puts nothing to her:
    the card keeps listening until something is asked. A go-on is asked
    where she has nothing to go on with ("Yeah, go ahead": do it)."""
    call, shown = _card()

    await shown.update([], set(), [], hearing=[("Dana", said)])

    assert not call.cards or call.cards[-1]["status"] == card.LISTENING


def test_the_picture_is_not_carried_in_the_page_script() -> None:
    """The script runs in every page Meet opens: a picture in it (megabytes
    as a data URL) kept Meet from loading. It is handed over after."""
    start = card.Start(name="A", image="data:image/png;base64," + "A" * 1000)

    assert "data:image" not in card.script(start)


def test_no_image_shows_initials() -> None:
    assert card.initials("Illiana Notes") == "IN"
    assert card.initials("notetaker") == "N"
    assert card.initials("  ") == "?"


# A page at an https address, as Meet's is: the camera and microphone are
# only offered to a secure page.
PAGE = "https://meet.test/"
# A card's picture with something in it, the shape one is pictured in.
SOLID = """() => {
  const c = document.createElement('canvas');
  c.width = 640; c.height = 320;
  const g = c.getContext('2d');
  g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
  return c.toDataURL();
}"""


# Whether the edges of a picture of the tile are bare background: the part
# Meet may cut. In a wide window it cut 5% off the top and the bottom.
BARE_EDGES = """async (src) => {
  const image = new Image();
  image.src = src;
  await image.decode();
  const c = document.createElement('canvas'), g = c.getContext('2d');
  c.width = image.width; c.height = image.height;
  g.drawImage(image, 0, 0);
  const bare = g.getImageData(0, 0, 1, 1).data;
  const x = c.width * 0.035, y = c.height * 0.085;
  const edges = [[0, 0, c.width, y], [0, c.height - y, c.width, y],
                 [0, 0, x, c.height], [c.width - x, 0, x, c.height]];
  return edges.every((edge) => g.getImageData(...edge).data.every(
    (v, i) => v === bare[i % 4]));
}"""


class Tile:
    """The card in a page: what it was last told to show, and what is drawn."""

    def __init__(self, page: Page) -> None:
        self.page = page

    async def ask(self, how: str) -> Any:
        return await self.page.evaluate(f"() => window.__meetingCard.{how}()")

    async def show(self, **update: Any) -> None:
        await card.show(self.page, **update)

    async def picture(self) -> str:
        return await self.ask("picture")

    async def fits(self) -> bool:
        """Nothing it wrote runs past the card, or under the host's corner."""
        return await self.ask("widest") <= 640 and await self.ask("cornerClear")

    async def hand_over(self, card_id: str) -> None:
        """The picture of a card she drew: solid, the shape one is pictured in."""
        picture = await self.page.evaluate(SOLID)
        await self.show(drawn={"id": card_id, "picture": picture})

    async def filled(self) -> None:
        """Her card is up, and reaches under the host's corner."""
        await self.page.wait_for_function("() => window.__meetingCard.panelShown()")
        assert not await self.ask("cornerClear")

    async def goes_on(self) -> bool:
        """Whether it moves by itself, over a few of the dots' beats."""
        first = await self.picture()
        for _ in range(4):
            await self.page.wait_for_timeout(300)
            if await self.picture() != first:
                return True
        return False


@asynccontextmanager
async def _card_page(start: card.Start) -> AsyncIterator[Page]:
    async with live_browser(BROWSER_ARGS) as browser:
        page = await browser.new_page()
        await page.route(PAGE, lambda route: route.fulfill(body="<html></html>"))
        await page.add_init_script(card.script(start))
        await page.goto(PAGE)
        yield page


@pytest.fixture
async def page() -> AsyncIterator[Page]:
    """A page with the card's script, as the bot's: an agent, camera on."""
    async with _card_page(card.Start(name="Illiana")) as page:
        yield page


@pytest.fixture
def tile(page: Page) -> Tile:
    return Tile(page)


async def _tracks(page: Page, constraints: str) -> list[str]:
    return await page.evaluate(
        f"""async () => {{
          const stream = await navigator.mediaDevices.getUserMedia({constraints});
          return stream.getTracks().map((t) => t.kind);
        }}"""
    )


async def test_the_camera_is_the_card_and_the_mic_its_voice(page: Page) -> None:
    assert await _tracks(page, "{video: true}") == ["video"]
    assert await _tracks(page, "{audio: true}") == ["audio"]
    assert sorted(await _tracks(page, "{audio: true, video: true}")) == [
        "audio",
        "video",
    ]


async def test_the_camera_is_sent_as_detail_not_motion(page: Page) -> None:
    """Sent as motion, Meet's encoder never refined a still card: the last
    one stayed behind it as a ghost."""
    hint = await page.evaluate(
        """async () => (await navigator.mediaDevices.getUserMedia({video: true}))
          .getVideoTracks()[0].contentHint"""
    )
    assert hint == "detail"


async def test_an_unchanged_card_still_sends_frames(page: Page) -> None:
    """Sent only when redrawn, Meet saw no picture from the moment the bot
    joined until its card first changed, and showed its initials."""
    frames = await page.evaluate(
        """async () => {
          const stream = await navigator.mediaDevices.getUserMedia({video: true});
          await new Promise((r) => setTimeout(r, 300));
          const video = document.createElement('video');
          video.muted = true;
          video.srcObject = stream;
          await video.play();
          let seen = 0;
          const count = () => { seen += 1; video.requestVideoFrameCallback(count); };
          video.requestVideoFrameCallback(count);
          await new Promise((r) => setTimeout(r, 1000));
          return seen;
        }"""
    )
    assert frames >= 5


async def _devices(page: Page) -> list[str]:
    return await page.evaluate(
        """async () => (await navigator.mediaDevices.enumerateDevices())
          .map((d) => d.kind).sort()"""
    )


async def test_meet_finds_the_card_and_the_voice_as_its_devices(page: Page) -> None:
    """The browser has none of its own: Meet would say "Camera not found"
    and never ask for one."""
    assert await _devices(page) == ["audioinput", "audiooutput", "videoinput"]


async def test_with_its_camera_off_no_picture_is_given() -> None:
    async with _card_page(card.Start(name="A", camera=False)) as page:
        assert await _tracks(page, "{audio: true, video: true}") == ["audio"]
        refused = await page.evaluate(
            """() => navigator.mediaDevices.getUserMedia({video: true})
              .then(() => '', (e) => e.name)"""
        )
        assert refused == "NotAllowedError"
        assert "videoinput" not in await _devices(page)


async def test_the_card_redraws_when_its_status_changes(tile: Tile) -> None:
    before = await tile.picture()
    await tile.show(status=card.ANSWERING)
    assert await tile.picture() != before


@pytest.mark.parametrize(
    ("status", "goes_on"),
    [
        (None, True),  # starting up: waiting on captions is no stuck tile
        (card.LISTENING, True),  # though nothing has been asked of her
        (card.NO_CAPTIONS, False),
    ],
)
async def test_her_dots_run_on_while_something_is_happening(
    tile: Tile, status: str | None, goes_on: bool
) -> None:
    if status is not None:
        await tile.show(status=status)

    assert await tile.goes_on() is goes_on


async def _typing(tile: Tile, status: str, working: bool) -> bool:
    """Whether the card's keys tap a moment after its request is ``status``
    (``working``: a runner has it)."""
    focus = card.Focus(question="Who owns billing?", status=status, working=working)
    await tile.show(status=card.ANSWERING, focus=focus.model_dump())
    await tile.page.wait_for_timeout(250)
    return await tile.ask("typing")


async def test_while_she_works_and_has_said_nothing_keys_tap() -> None:
    """The chat's own key taps (``taps.js``), into her mic: the room hears
    her working instead of her saying what she is looking up. Once she
    speaks, or with the sound off, the keys are quiet."""
    if not card.TAPS.exists():
        pytest.skip("no web frontend, so no taps.js: the card goes without")
    async with _card_page(card.Start(name="Illiana", sound="desk")) as page:
        tile = Tile(page)
        assert await tile.ask("typing") is False
        assert await _typing(tile, card.ANSWERING_ITEM, working=True) is True
        assert await _typing(tile, "answering on laptop", working=True) is True
        assert await _typing(tile, card.SAYING, working=False) is False
    async with _card_page(card.Start(name="Illiana")) as page:
        assert await _typing(Tile(page), card.ANSWERING_ITEM, working=True) is False


async def test_answering_it_presents_one_request_and_keeps_the_corner_clear(
    tile: Tile,
) -> None:
    """Answering, the card is the request: a long question is cut to fit,
    never drawn past the card, and the bottom right (where Meet lays the
    host's own picture) is left empty. With nothing, the card it was
    (one held still: Listening's dots run on)."""
    await tile.show(status=card.NO_CAPTIONS)
    idle = await tile.picture()
    focus = card.Focus(
        question="Why " * 60,
        status=card.SAYING,
        verdict="Yes, " * 40,
        detail="Because " * 40,
    )
    pill = card.Pill(question="How does a request hit the database?", mark=card.NEXT)

    await tile.show(
        status=card.ANSWERING,
        focus=focus.model_dump(),
        pills=[pill.model_dump()] * 6,
    )
    assert await tile.picture() != idle and await tile.fits()

    await tile.show(status=card.NO_CAPTIONS, focus=None, pills=[])
    assert await tile.picture() == idle


async def test_a_card_she_drew_takes_the_whole_tile(tile: Tile) -> None:
    """A chart or table is read while she talks through it: nothing else is
    on the tile, and it reaches under the host's corner."""
    focus = card.Focus(
        question="Top three tickets?",
        status=card.SAYING,
        card="c1",
        verdict="These three.",
    )
    await tile.show(status=card.ANSWERING, focus=focus.model_dump(), pills=[])
    in_words = await tile.picture()

    # Its picture is handed over once, by its id, apart from the focus.
    await tile.hand_over("c1")

    await tile.filled()
    drawn = await tile.picture()
    assert drawn != in_words
    assert await tile.page.evaluate(BARE_EDGES, drawn)


async def test_a_card_is_laid_out_high_enough_for_a_full_one(tile: Tile) -> None:
    """What does not fit its picture is cut off: a table's 8 rows end at 280
    (``TILE_ROWS``), and a bar chart of 10 labels them all from 288."""
    panel = await tile.ask("panel")

    assert panel["height"] >= 288


async def test_a_page_of_hers_is_the_card_she_drew_for_it(tile: Tile) -> None:
    """A page she answered with a card is that card, once its picture is
    in; handed many, the tile keeps the ones it shows."""
    shown = {"title": "Projects", "text": "Five projects.", "card": "c1"}
    await tile.show(status=card.LISTENING, page=shown)
    in_words = await tile.picture()

    for n in range(1, 30):
        await tile.hand_over(f"c{n}")
        await tile.show(page=shown | {"card": f"c{n}"})
        await tile.filled()
    assert await tile.picture() != in_words

    await tile.show(page=shown)
    assert not await tile.ask("panelShown")


async def test_a_page_of_hers_is_the_tile_alone(tile: Tile) -> None:
    """Its title over its text on a panel, each line wrapped and the rest
    cut where the panel runs out; not her name or her status.
    Gone, the card is hers again."""
    idle = await tile.picture()
    text = "Login loops on Safari\n\nSearch is slow\n" + "and more " * 80
    shown = {"title": "Top bugs", "text": text}

    await tile.show(status=card.LISTENING, page=shown)
    paged = await tile.picture()
    assert paged != idle
    await tile.show(status="Thinking", page=shown)
    assert await tile.picture() == paged

    await tile.show(page=None)
    assert await tile.picture() != paged


def _pcm(seconds: float, rate: int = 16_000) -> bytes:
    """A tone as PCM16 mono: what a live voice sends, a piece at a time."""
    samples = (
        int(8000 * math.sin(2 * math.pi * 440 * n / rate))
        for n in range(int(rate * seconds))
    )
    return b"".join(struct.pack("<h", s) for s in samples)


def _tone(seconds: float) -> bytes:
    """A short WAV tone: what the page decodes as it would TTS's audio."""
    rate = 16_000
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(_pcm(seconds, rate))
    return out.getvalue()


async def test_speech_plays_into_the_mic_and_says_how_long(page: Page) -> None:
    seconds = await card.speak(page, _tone(0.5))

    assert seconds == pytest.approx(0.5, abs=0.05)


async def test_speech_still_being_made_plays_piece_after_piece(page: Page) -> None:
    """A live voice sends its speech in pieces as it is made: each plays
    after the one before, and the page says how much is still to play."""
    sent = time.monotonic()
    first = await card.stream(page, _pcm(0.25, 24_000), 24_000)
    second = await card.stream(page, _pcm(0.25, 24_000), 24_000)
    # Some of the first piece has played by the time the second is queued:
    # at most as long as the two took to send.
    played = time.monotonic() - sent

    assert first == pytest.approx(0.25, abs=0.05)
    assert 0.5 - played - 0.05 <= second <= 0.5 + 0.05


async def test_silenced_what_was_playing_stops_and_the_next_plays_at_once(
    page: Page,
) -> None:
    """Told to stop, what she was saying is cut off: what she says next
    plays at once, not after it."""
    await card.speak(page, _tone(0.5))

    await card.silence(page)
    after = await card.speak(page, _tone(0.25))

    assert after == pytest.approx(0.25, abs=0.05)


BUGS = {
    "stats": [{"label": "Open", "value": 15, "was": 2, "alarm": True}],
    "rows": [{"label": "New", "values": [1] * 8}],
    "steps": [],
    "note": "",
}
# A part too small for its count, one with nobody in it, and as many named
# at as much length as there may be.
STEP = {
    "label": "A step with as long a name as allowed",
    "parts": [
        {"label": f"{n} {'long ' * 7}", "count": count, "standing": "done"}
        for n, count in enumerate([9999, 1, 0, 1, 1, 1])
    ],
}


STEPS = {"steps": [STEP] * MOST_STEPS, "note": "This week " * 12}
ONE_STEP = {"steps": [STEP], "note": ""}


# What a page can draw, under its title.
DRAWN = pytest.mark.parametrize(
    "board",
    [None, BUGS, STEPS, ONE_STEP],
    ids=["text", "bugs", "steps", "one step"],
)


@DRAWN
async def test_a_page_takes_the_whole_tile(
    tile: Tile, board: dict[str, Any] | None
) -> None:
    """It runs the tile's width and down to its foot, under the host's
    corner as a card she drew does; nothing written runs past it."""
    text = "and more " * 80
    await tile.show(page={"title": "Board", "text": text, "board": board})

    assert not await tile.ask("cornerClear")
    assert await tile.ask("widest") <= 640


async def test_labels_that_stand_alike_are_told_apart(page: Page) -> None:
    """Booked and started are both under way: in one color, neither count
    could be matched to its name. Nor may one pass for another standing."""
    standings = ["done", "done", "under_way", "under_way", "waiting", "waiting"]
    parts = [
        {"label": str(n), "count": 5, "standing": standing}
        for n, standing in enumerate(standings)
    ]
    board = {"steps": [{"label": "Call", "parts": parts}], "note": ""}
    shown = TilePage.model_validate({"title": "Steps", "text": "", "board": board})
    await page.set_content(card.preview_document(shown))

    # Just inside each part's left edge, clear of its count.
    colors = await page.evaluate(
        """(parts) => {
          const c = document.querySelector('canvas'), g = c.getContext('2d');
          return [...Array(parts).keys()].map((n) => {
            const x = 0.04 + 0.92 * (168 + 472 * (n + 0.15) / parts) / 640;
            return [...g.getImageData(c.width * x, c.height / 2, 1, 1).data];
          });
        }""",
        len(parts),
    )
    for one, other in combinations(colors, 2):
        assert sum(abs(a - b) for a, b in zip(one, other, strict=True)) > 60


async def test_a_preview_draws_the_page_on_its_own(page: Page) -> None:
    shown = TilePage(title="Goals", text="Ship pages")
    await page.set_content(card.preview_document(shown))

    canvas = page.locator("canvas")
    assert await canvas.is_visible()
    blank = "() => document.querySelector('canvas').toDataURL().length < 5000"
    assert not await page.evaluate(blank)


def test_she_is_not_listening_until_the_call_says_so() -> None:
    """On her way in captions are not on yet: nothing said would reach her."""
    script = card.script(card.Start(name="Notes"))

    assert f'"status": "{card.STARTING}"' in script


async def test_captions_on_take_the_tile_from_starting_up_to_listening() -> None:
    """The page starts on "Starting up": a card that took it to be saying
    "Listening" already sent no change, and it stayed there."""
    call, shown = _card()

    await shown.update([], set(), [])

    assert [c["status"] for c in call.cards if "status" in c] == [card.LISTENING]


async def test_her_tile_wears_the_app_theme(page: Page) -> None:
    """The tile is the app's own dark theme (``palette.json``), not colours
    of its own."""
    await page.set_content(card.preview_document(TilePage(title="Goals", text="Ship")))

    corner = await page.evaluate(
        "() => [...document.querySelector('canvas').getContext('2d')"
        ".getImageData(2, 2, 1, 1).data]"
    )
    dark = PALETTE["dark"]["base-200"]
    assert corner[:3] == [int(dark[i : i + 2], 16) for i in (1, 3, 5)]


@DRAWN
async def test_nothing_is_drawn_where_meet_crops(
    page: Page, board: dict[str, Any] | None
) -> None:
    """Meet fills a viewer's window with her tile, cutting its edges: every
    screen keeps a margin of bare background for it to cut."""
    long = "A title long enough to run the whole width of the tile " * 3
    shown = TilePage.model_validate({"title": long, "text": long, "board": board})
    await page.set_content(card.preview_document(shown))

    drawn = await page.evaluate("() => document.querySelector('canvas').toDataURL()")
    assert await page.evaluate(BARE_EDGES, drawn)
