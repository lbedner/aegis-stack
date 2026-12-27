"""Leaving a full-screen call (static/js/voice.js, run in node): the chat it
goes back to is the browser's copy from before the call, so it asks for the
conversation the call was in."""

from pathlib import Path

import pytest

from tests.web.node import EVENTS, STORAGE, run

VOICE_JS = Path("app/components/web_frontend/static/js/voice.js")

# One page of the app: the stage has no thread, the chat has one; both
# share the tab's storage. ``later`` runs what was put off for the last save.
STUBS = (
    EVENTS
    + STORAGE
    + """
global.sessionStorage = storage({});
let answering = null;
const page = { querySelector: (sel) => (sel === '[data-stream]' ? answering : null) };
let thread = null;
let open = null;
const asked = [];
global.window = { addEventListener: on };
const put_off = [];
global.setTimeout = (fn) => put_off.push(fn);
const later = () => put_off.splice(0).forEach((fn) => fn());
global.document = {
  addEventListener: on,
  body: { addEventListener: on },
  getElementById: (id) => (id === 'chat-live' ? { dataset: { thread: '/chat/conversations/' } } : null),
  querySelector: () => null,
  querySelectorAll: () => [],
};
global.chatThread = () => thread;
global.conversationId = () => open;
global.setConversation = (id) => { open = id; };
global.htmx = { ajax: (verb, url) => asked.push(url) };
require(VOICE_JS);
const stage = (id) => { window.chatStage = {}; thread = null; open = id; fire('pagehide', {}); };
const chat = () => { delete window.chatStage; thread = page; open = null; fire('pageshow', {}); };
"""
)


def _asked(steps: str) -> list[str]:
    return run(
        STUBS + steps + "\nconsole.log(JSON.stringify(asked));",
        VOICE_JS=VOICE_JS,
    )


def test_the_chat_a_stage_goes_back_to_shows_the_calls_turns() -> None:
    """Back to the chat showed it empty, the call and its charts nowhere
    (2026-12-24). Asked again for a last turn, saved as the call closed."""
    turns = "/chat/conversations/c1"
    assert _asked("stage('c1'); chat();") == [turns]
    assert _asked("stage('c1'); chat(); later();") == [turns, turns]


def test_the_second_look_leaves_a_newer_turn_alone() -> None:
    """A question typed, or another conversation opened, in that moment was
    wiped off the screen by the reload, its answer written to nothing."""
    turns = ["/chat/conversations/c1"]
    assert _asked("stage('c1'); chat(); answering = {}; later();") == turns
    assert _asked("stage('c1'); chat(); open = 'c2'; later();") == turns


@pytest.mark.parametrize(
    "steps",
    [
        # Left standing, the stage's conversation would replace a newer one.
        "stage('c1'); chat(); asked.length = 0; chat();",
        "stage(null); chat();",
        "thread = page; open = 'c2'; fire('pagehide', {}); chat();",
    ],
    ids=["a_later_page", "a_stage_nobody_called_on", "the_chat_itself_left"],
)
def test_only_the_page_right_after_a_calls_stage_asks(steps: str) -> None:
    assert _asked(steps) == []
