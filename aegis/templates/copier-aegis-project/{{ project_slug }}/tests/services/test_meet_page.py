"""The Meet page module (``meet.MeetPage``) against a fake Meet page: the
lobby, the waiting room, the call, chat, being turned away and the call
ending. It runs in the browser container, so it is skipped where none is
up. The fake is shaped like the real Meet page as last checked (October
2026); when Meet changes, ``meet.py`` and this page change together."""

import asyncio
from collections.abc import AsyncIterator

from playwright.async_api import Page
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.meetings.domains.bot import card
from app.services.meetings.domains.bot import meet as meet_module
from app.services.meetings.domains.bot import run as bot
from app.services.meetings.domains.bot.meet import CallState, MeetPage, merge_caption
from app.services.meetings.models import Caption, MeetingStatus
from app.services.meetings.service import MeetingsService
from tests._browser import live_browser
from tests._meetings import MEET, SAID, SHOWN, bot_on

# The bot beats on every look in the full run, by design.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)

# ``window.said`` is what the bot last sent in chat; the host is played by
# ``admit()``, ``deny()`` and ``end()``, and whoever talks by ``caption()``
# (a new block) and ``more()`` (the last block grows).
FAKE_MEET = """
<html><body>
<div id="media">
  <button onclick="window.media = 'on'; media.remove()">Use microphone and camera</button>
  <button onclick="window.media = 'off'; media.remove()">
    Continue without microphone and camera</button>
</div>
<button id="mic" aria-label="Turn off microphone (ctrl + d)" onclick="toggleMic()">mic</button>
<button id="camera" aria-label="Turn on camera (ctrl + e)" onclick="toggleCamera()">camera</button>
<div id="lobby">
  <input type="text" aria-label="Your name">
  <button onclick="lobby.hidden = true; note.textContent = 'Asking to be let in...'">
    Ask to join</button>
</div>
<div id="note"></div>
<div id="call" hidden>
  <span id="people-label" hidden>People</span>
  <div role="button" aria-labelledby="people-label"><div>3</div></div>
  <button aria-label="Chat with everyone" onclick="chat.hidden = false">Chat</button>
  <button aria-label="Leave call" onclick="end('You left the meeting')">Leave</button>
  <button aria-label="Turn on captions (c)" onclick="captions.hidden = false">cc</button>
  <textarea id="chat" hidden aria-label="Send a message"
    onkeydown="if (event.key === 'Enter') { window.said = this.value; this.value = ''; }">
  </textarea>
</div>
<div id="captions" role="region" aria-label="Captions" hidden>
  <div><button aria-label="Jump to most recent captions">Jump to bottom</button></div>
</div>
<script>
  function caption(name, text) {
    const block = document.createElement('div');
    block.innerHTML = '<span>' + name + '</span><div>' + text + '</div>';
    captions.insertBefore(block, captions.lastElementChild);
  }
  function more(text) {
    const blocks = captions.children;
    blocks[blocks.length - 2].lastElementChild.textContent += ' ' + text;
  }
  // Meet's shortcuts: ``c`` turns the captions on, ctrl+alt+c opens the
  // chat (off with ``window.shortcuts = false``).
  document.addEventListener('keydown', (event) => {
    if (window.shortcuts === false || event.key !== 'c') return;
    if (event.ctrlKey && event.altKey) chat.hidden = false;
    else if (!event.ctrlKey) captions.hidden = false;
  });
  function admit() { note.textContent = ''; call.hidden = false; }
  function toggleMic() {
    const on = mic.getAttribute('aria-label').startsWith('Turn off');
    mic.setAttribute('aria-label', (on ? 'Turn on' : 'Turn off') + ' microphone (ctrl + d)');
  }
  // Meet keeps the camera as the account last left it: here, off.
  function toggleCamera() {
    const on = camera.getAttribute('aria-label').startsWith('Turn off');
    camera.setAttribute('aria-label', (on ? 'Turn on' : 'Turn off') + ' camera (ctrl + e)');
  }
  function deny() { note.textContent = 'Someone in the call denied your request to join'; }
  function end(text) { call.remove(); note.textContent = text; }
  // What Meet puts over the call once someone is in: that a notetaker is
  // on (answered "Join now"), then a tip about the camera ("Got it"), each
  // covering everything under it.
  function prompts() {
    for (const answer of ['Join now', 'Got it']) {
      const prompt = document.createElement('div');
      prompt.setAttribute('role', 'dialog');
      prompt.className = 'prompt';
      prompt.style = 'position: fixed; inset: 0; background: #000; z-index: 9';
      prompt.innerHTML = '<button>Leave</button><button>' + answer + '</button>';
      prompt.lastElementChild.onclick = () => prompt.remove();
      document.body.appendChild(prompt);
    }
  }
</script>
</body></html>
"""


# What its mic's and camera's buttons say while each is off, and on.
MIC_OFF, MIC_ON = (f"Turn {to} microphone (ctrl + d)" for to in ("on", "off"))
CAMERA_OFF, CAMERA_ON = (f"Turn {to} camera (ctrl + e)" for to in ("on", "off"))


def test_a_block_meet_trimmed_keeps_the_start_already_heard() -> None:
    assert merge_caption(SAID, SHOWN) == SAID + " Let me just"


def test_a_block_that_grows_or_is_corrected_is_what_meet_shows() -> None:
    assert merge_caption("Hello", "Hello there.") == "Hello there."
    assert merge_caption("Okay testing one", "Okay, testing one two.") == (
        "Okay, testing one two."
    )
    assert merge_caption("", "Hi.") == "Hi."


@pytest.fixture
async def meet() -> AsyncIterator[MeetPage]:
    async with live_browser() as browser:
        page = await browser.new_page()
        await page.set_content(FAKE_MEET)
        yield MeetPage(page)


@pytest.fixture
async def in_call(meet: MeetPage) -> MeetPage:
    """The host has let it in."""
    await meet.ask_to_join("Notes")
    await meet.page.evaluate("admit()")
    return meet


@pytest.fixture
async def talks(in_call: MeetPage, monkeypatch: pytest.MonkeyPatch) -> MeetPage:
    """It is about to speak, its mic open at once."""
    monkeypatch.setattr(meet_module, "FIRST_UNMUTE", 0.0)
    return in_call


async def _label(meet: MeetPage, control: str) -> str | None:
    """What a control says it does now."""
    return await meet.page.get_attribute(control, "aria-label")


async def test_it_asks_to_join_by_name_and_waits(meet: MeetPage) -> None:
    await meet.ask_to_join("Notes")

    assert await meet.state() == CallState.WAITING
    assert await meet.page.input_value("[aria-label='Your name']") == "Notes"


async def test_it_joins_with_its_camera_and_mic_and_the_mic_off(
    meet: MeetPage,
) -> None:
    """The card's script answers for both (``card``); muted until it
    speaks."""
    await meet.ask_to_join("Notes")

    assert await meet.page.evaluate("window.media") == "on"
    assert await _label(meet, "#mic") == MIC_OFF


async def test_its_camera_is_on_as_it_joins_though_meet_kept_it_off(
    meet: MeetPage,
) -> None:
    """Its card and face from the first moment: Meet keeps the camera as
    the account last left it."""
    camera = MeetPage(meet.page, camera=True)
    await camera.ask_to_join("Notes")

    assert await _label(meet, "#camera") == CAMERA_ON
    assert ("camera", "label") in _took(camera)


async def test_an_agent_with_its_camera_off_joins_with_it_off(meet: MeetPage) -> None:
    await meet.ask_to_join("Notes")

    assert await _label(meet, "#camera") == CAMERA_OFF


async def test_it_stays_unmuted_through_an_answer_until_hushed(
    talks: MeetPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Muted between sentences, Meet opened the mic late for each and cut
    every one's start: unmuted from its first sound until hushed."""
    heard: list[str | None] = []

    async def speak(page: Page, audio: bytes) -> float:
        heard.append(await _label(talks, "#mic"))
        return 0.0

    monkeypatch.setattr(card, "speak", speak)
    await talks.speak(b"One.")
    between = await _label(talks, "#mic")
    await talks.speak(b"Two.")
    await talks.hush()

    assert heard == [MIC_ON, MIC_ON] and between == MIC_ON
    assert await _label(talks, "#mic") == MIC_OFF


async def test_a_live_voice_keeps_the_mic_open_until_it_is_hushed(
    talks: MeetPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Meet opens a mic late: unmuted for each answer, a live voice lost its
    first second every time. The mic opens on its first piece and stays open
    (silent between answers) until the voice is done."""

    async def stream(page: Page, pcm: bytes, rate: int) -> float:
        return 0.0

    monkeypatch.setattr(card, "stream", stream)
    await talks.stream(b"\x00\x01", 24_000)
    await asyncio.sleep(0.2)
    talking = await _label(talks, "#mic")
    await talks.hush()

    assert talking == MIC_ON
    assert await _label(talks, "#mic") == MIC_OFF


async def test_a_live_voice_is_fed_no_further_ahead_than_it_plays(
    talks: MeetPage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A live voice is made faster than it plays: taken all at once, the call
    held seconds of it and her session counted it heard, so cut in on, she
    was cut off past where the room was. Each piece is taken once no more
    than ``AHEAD_SECONDS`` is left to play."""
    monkeypatch.setattr(meet_module, "AHEAD_SECONDS", 0.1)

    async def stream(page: Page, pcm: bytes, rate: int) -> float:
        return 0.4  # left to play

    monkeypatch.setattr(card, "stream", stream)
    loop = asyncio.get_running_loop()
    began = loop.time()
    await talks.stream(b"\x00\x01", 24_000)

    assert loop.time() - began >= 0.3


async def test_it_waits_for_meet_to_draw_its_lobby(meet: MeetPage) -> None:
    """Meet draws the lobby a while after the page loads."""
    await meet.page.evaluate(
        "lobby.hidden = true; setTimeout(() => { lobby.hidden = false; }, 500)"
    )

    await meet.ask_to_join("Notes")

    assert await meet.state() == CallState.WAITING


async def test_the_waiting_room_is_not_the_call(meet: MeetPage) -> None:
    """Meet's waiting room has a Leave button too."""
    await meet.ask_to_join("Notes")
    await meet.page.evaluate(
        "call.hidden = false;"
        "note.textContent = 'Please wait until a meeting host brings you into the call'"
    )

    assert await meet.state() == CallState.WAITING


async def test_once_admitted_it_counts_people_and_talks_in_chat(
    in_call: MeetPage,
) -> None:
    await in_call.say("Notes is taking notes.")

    look = await in_call.look()
    assert look.state == CallState.IN_CALL
    assert look.people == 3
    assert await in_call.page.evaluate("window.said") == "Notes is taking notes."


async def test_meets_prompts_over_the_call_are_answered_before_it_talks(
    in_call: MeetPage,
) -> None:
    """A notetaker's notice and a camera tip cover the chat and the
    captions button: answered, both still work."""
    await in_call.page.evaluate("prompts()")

    await in_call.say("Notes is taking notes.")
    assert await in_call.page.evaluate("window.said") == "Notes is taking notes."

    await in_call.page.evaluate("prompts()")
    assert await in_call.turn_on_captions()
    assert await in_call.page.locator(".prompt").count() == 0


async def test_captions_already_on_count_as_on(in_call: MeetPage) -> None:
    """Meet keeps an account's captions on from its last call: there is
    no button to turn them on, and they are on."""
    await in_call.page.evaluate("captions.hidden = false")
    await in_call.page.locator("[aria-label^='Turn on captions']").evaluate(
        "b => b.remove()"
    )

    assert await in_call.turn_on_captions()
    assert ("captions", "already") in _took(in_call)


async def _without(meet: MeetPage, label: str) -> None:
    """Meet's control named ``label`` gone, as when Meet renames it."""
    await meet.page.locator(f"[aria-label^='{label}']").evaluate("b => b.remove()")


def _took(meet: MeetPage) -> dict[tuple[str, str], str | None]:
    """What the bot did on the page since the last look, and what the page
    showed where it was kept."""
    return {(step, how): seen for step, how, seen, _ in meet.taken()}


async def test_captions_without_their_button_come_on_by_meets_shortcut(
    in_call: MeetPage,
) -> None:
    """What the page showed instead is kept: what to look for it as now."""
    await _without(in_call, "Turn on captions")

    assert await in_call.turn_on_captions()

    took = _took(in_call)
    assert ("join", "label") in took
    assert "Leave call" in (took[("captions", "shortcut")] or "")


async def test_a_shortcut_meet_was_not_ready_for_is_pressed_again(
    in_call: MeetPage,
) -> None:
    """Meet ignores the key for a moment after letting it in: pressed only
    once a call, captions then never came on."""
    await in_call.page.evaluate("window.shortcuts = false")
    await _without(in_call, "Turn on captions")
    assert not await in_call.turn_on_captions()

    await in_call.page.evaluate("window.shortcuts = true")

    assert await in_call.turn_on_captions()


LATE = "setTimeout(() => { window.shortcuts = true }, 1000)"


async def test_a_try_that_works_the_second_time_keeps_no_miss(
    in_call: MeetPage,
) -> None:
    await in_call.page.evaluate(f"window.shortcuts = false; {LATE}")
    await _without(in_call, "Turn on captions")

    assert await in_call.turn_on_captions(wait_ms=100)

    assert ("captions", "missed") not in _took(in_call)


async def test_a_chat_shortcut_meet_was_not_ready_for_is_pressed_again(
    in_call: MeetPage,
) -> None:
    await in_call.page.evaluate(f"window.shortcuts = false; {LATE}")
    await _without(in_call, "Chat with everyone")

    await in_call.say("hello")

    assert await in_call.page.evaluate("window.said") == "hello"


async def test_captions_on_with_nobody_speaking_yet_count_as_on(
    in_call: MeetPage,
) -> None:
    """Meet adds its captions region the moment captions come on, but with
    nobody speaking it has no size, so it is not visible: on all the same.
    Waiting for it to be visible missed them, and the card said "Can't see
    captions" until someone spoke and the next beat found them."""
    await in_call.page.evaluate(
        "captions.replaceChildren(); captions.style.height = '0'"
    )
    await _without(in_call, "Turn on captions")

    assert await in_call.turn_on_captions()
    assert ("captions", "shortcut") in _took(in_call)


async def test_captions_meet_draws_a_while_after_it_is_in_are_waited_for(
    in_call: MeetPage,
) -> None:
    """Meet draws the captions button seconds after letting it in: on its
    way in it waits for it, not for its shortcut."""
    await in_call.page.evaluate(
        "window.shortcuts = false;"
        "const button = document.querySelector('[aria-label^=\"Turn on captions\"]');"
        "button.remove(); setTimeout(() => call.appendChild(button), 500)"
    )
    in_call.taken()

    assert await in_call.turn_on_captions(wait_ms=5000)

    assert list(_took(in_call)) == [("captions", "label")]


async def test_the_chat_without_its_button_opens_by_meets_shortcut(
    in_call: MeetPage,
) -> None:
    await _without(in_call, "Chat with everyone")

    await in_call.say("Notes is taking notes.")

    assert await in_call.page.evaluate("window.said") == "Notes is taking notes."
    assert ("chat", "shortcut") in _took(in_call)


async def test_a_control_nothing_works_is_kept_missed_once(in_call: MeetPage) -> None:
    await in_call.page.evaluate("window.shortcuts = false")
    await _without(in_call, "Turn on captions")
    in_call.taken()

    assert not await in_call.turn_on_captions()
    assert not await in_call.turn_on_captions()

    took = _took(in_call)
    assert list(took) == [("captions", "missed")]
    assert "Leave call" in (took[("captions", "missed")] or "")


async def test_its_mic_never_switched_blind(in_call: MeetPage) -> None:
    """Meet's mic shortcut toggles: pressed not knowing which way it is,
    it could leave the mic open, so a mic without its button is missed."""
    await in_call.page.locator("#mic").evaluate("b => b.remove()")

    await in_call.unmute()

    assert ("mic", "missed") in _took(in_call)


async def test_a_look_is_one_trip_to_the_page(in_call: MeetPage) -> None:
    """Where the bot is, the captions and how many are in: read together
    on every look, each read its own trip once cost a look six."""
    await in_call.page.evaluate("captions.hidden = false; caption('Ada', 'Hi.')")
    trips = 0
    evaluate = in_call.page.evaluate

    async def counted(*args: object, **kwargs: object) -> object:
        nonlocal trips
        trips += 1
        return await evaluate(*args, **kwargs)  # type: ignore[arg-type]

    in_call.page.evaluate = counted  # type: ignore[method-assign]
    look = await in_call.look()

    assert trips == 1
    assert (look.state, look.people) == (CallState.IN_CALL, 3)
    assert [(c.speaker, c.text) for c in look.captions] == [("Ada", "Hi.")]


async def test_a_caption_that_moves_is_told_at_once(in_call: MeetPage) -> None:
    """The page tells the bot as soon as a caption moves, not on its next
    look: only the blocks that moved, a few at a time, read as a look reads
    them (the same line as the block grows)."""
    told: list[list[Caption]] = []
    await in_call.page.evaluate("captions.hidden = false; caption('Ada', 'Hi.')")
    await in_call.watch_captions(told.append)

    await in_call.page.evaluate("caption('Leonard', 'Hey Notes,')")
    await in_call.page.evaluate("more('who owns this?')")
    for _ in range(40):
        if told and told[-1][-1].text == "Hey Notes, who owns this?":
            break
        await asyncio.sleep(0.05)

    look = await in_call.look()
    assert [(c.speaker, c.text) for c in told[-1]] == [
        ("Leonard", "Hey Notes, who owns this?")
    ]
    assert told[-1][0].line == look.captions[-1].line
    assert len(told) <= 2  # the two changes, close together, told as one or two


async def test_waiting_to_be_let_in_a_look_reads_no_captions(meet: MeetPage) -> None:
    await meet.ask_to_join("Notes")

    look = await meet.look()

    assert (look.state, look.captions, look.people) == (CallState.WAITING, [], None)


async def test_captions_read_as_lines_that_grow(in_call: MeetPage) -> None:
    """Meet writes a speaker's block as they talk: it stays one line."""
    await in_call.turn_on_captions()
    await in_call.page.evaluate("caption('Leonard', 'Okay.')")
    first = (await in_call.look()).captions

    await in_call.page.evaluate("more('Testing.'); caption('Ada', 'Hello.')")
    after = (await in_call.look()).captions

    assert [(c.speaker, c.text) for c in first] == [("Leonard", "Okay.")]
    assert [(c.speaker, c.text) for c in after] == [
        ("Leonard", "Okay. Testing."),
        ("Ada", "Hello."),
    ]
    assert after[0].line == first[0].line != after[1].line


async def test_a_denied_request_reads_as_refused(meet: MeetPage) -> None:
    await meet.ask_to_join("Notes")
    await meet.page.evaluate("deny()")

    assert await meet.state() == CallState.REFUSED


async def test_a_prompt_over_the_call_does_not_keep_it_in(in_call: MeetPage) -> None:
    await in_call.page.evaluate("prompts()")

    await in_call.leave()

    assert await in_call.state() == CallState.ENDED


async def test_leaving_ends_the_call(in_call: MeetPage) -> None:
    await in_call.leave()

    assert await in_call.state() == CallState.ENDED


async def test_the_bot_runs_a_whole_meeting_on_the_page(
    meet: MeetPage, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The host admits it, it announces itself, someone speaks, the call
    ends: the row ends left, the announcement went to the chat, and what was
    said is in the transcript."""
    bot_on(monkeypatch, async_db_session, meet, poll_seconds=0.05)
    # One beat, not one a look: a beat runs beside the run, and both would be
    # on the test's one session at once.
    monkeypatch.setattr(bot, "BEAT_SECONDS", 60)
    # The host lets the bot in; once it has spoken, Ada does, and the call
    # ends once the bot has read her (it marks what it read ``data-line``):
    # a fixed delay lost the race on a busy machine.
    await meet.page.add_script_tag(
        content="lobby.querySelector('button').addEventListener("
        "'click', () => setTimeout(admit, 100));"
        "const ended = () => document.querySelector('[data-line]')"
        " ? setTimeout(() => end('The call has ended'), 100)"
        " : setTimeout(ended, 50);"
        "chat.addEventListener('keydown', (e) => { if (e.key === 'Enter') {"
        " caption('Ada', 'Hello there.'); ended(); } });"
    )
    meeting = await MeetingsService(async_db_session, None).request(MEET, "Notes")

    await bot.run_meeting(meeting.id)  # type: ignore[arg-type]

    await async_db_session.refresh(meeting)
    assert meeting.status == MeetingStatus.LEFT, meeting.failure_reason
    assert meeting.joined_at and meeting.left_at
    assert (await meet.page.evaluate("window.said")).startswith("Notes is taking")
    lines = await MeetingsService(async_db_session, None).transcript(meeting)
    assert [(speaker, line.text) for speaker, line in lines] == [
        ("Ada", "Hello there.")
    ]
