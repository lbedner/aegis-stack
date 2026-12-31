"""The player (static/js/timeline.js), run in node: what is lit at a moment,
where a step back or forward lands, how the clock runs. It knows nothing
of what it plays; a page hands it steps (``when``, ``how long``, what they
light and how)."""

import json
from pathlib import Path
from typing import Any

from tests.web.node import EVENTS, call, run

TIMELINE_JS = Path("app/components/web_frontend/static/js/timeline.js")

STEPS = [
    {"at": 0, "ms": 40, "targets": ["#server"], "state": "active"},
    {"at": 5, "ms": 3, "targets": ["#db", "#line"], "state": "active"},
    {"at": 10, "ms": 20, "targets": ["#db"], "state": "stall"},
    {"at": 31, "ms": 2, "targets": ["#api"], "state": "failed"},
]


def _js(expression: str) -> Any:
    return call(TIMELINE_JS, expression.replace("STEPS", json.dumps(STEPS)))


def test_a_moment_lights_what_is_running_then_and_what_ran_before() -> None:
    moments = _js("[6, 9, 12, 32, 50].map((t) => c.frameAt(STEPS, t))")
    querying, between, stalled, failing, over = moments
    assert querying == {"#server": "active", "#db": "active", "#line": "active"}
    # The query is over: done; the slow one later holds the same node.
    assert between == {"#server": "active", "#db": "done", "#line": "done"}
    assert stalled["#db"] == "stall"
    assert failing["#api"] == "failed"
    assert over == {"#server": "done", "#db": "done", "#line": "done", "#api": "done"}


def test_a_failure_outranks_whatever_else_lights_the_same_thing() -> None:
    steps = [
        {"at": 0, "ms": 10, "targets": ["#x"], "state": "active"},
        {"at": 2, "ms": 2, "targets": ["#x"], "state": "failed"},
    ]
    assert call(TIMELINE_JS, f"c.frameAt({json.dumps(steps)}, 3)") == {"#x": "failed"}


def test_a_step_too_short_to_see_is_held_for_the_floor() -> None:
    """A 3 ms query at full speed is one frame; held for ``floor`` it shows."""
    shown, held = _js("[c.frameAt(STEPS, 9, 0), c.frameAt(STEPS, 9, 5)]")
    assert (shown["#db"], held["#db"]) == ("done", "active")


def test_stepping_lands_on_each_steps_start() -> None:
    """Forward past the last step is the end; back from the first, the start."""
    asked = [(0, 1), (7, 1), (31, 1), (12, -1), (10, -1), (0, -1)]
    landed = _js(f"{json.dumps(asked)}.map(([t, by]) => c.stepFrom(STEPS, t, by))")
    assert landed == [5, 10, 40, 10, 5, 0]


def test_the_clock_runs_at_its_speed_and_stops_at_the_end() -> None:
    assert _js(
        "[c.tick(STEPS, 10, 50, 0.2), c.tick(STEPS, 39, 1000, 1), c.endOf(STEPS)]"
    ) == [20, 40, 40]


def test_a_late_frame_does_not_jump_the_clock() -> None:
    """A frame held up (the page still loading, the tab away) moves the
    clock one frame's worth at most, so a speed plays as long every time."""
    late, most = _js("[c.tick(STEPS, 0, 400, 0.1), c.tick(STEPS, 0, 50, 0.1)]")
    assert late == most


# A player over ``STEPS`` in a page that asks for reduced motion (or not):
# what plays it (a timer, or frames), and the moment shown at each beat.
PLAYER = (
    EVENTS
    + """
const beats = [], used = [], sent = [];
global.setInterval = (fn, ms) => { used.push(`every ${ms} ms`); beats.push(fn); return 7; };
global.clearInterval = (id) => { used.push(`stopped ${id}`); };
global.requestAnimationFrame = () => { used.push('a frame'); return 1; };
global.cancelAnimationFrame = () => {};
global.window = { matchMedia: () => ({ matches: REDUCED }) };
const clock = {}, clicks = {};
const root = {
  querySelector: (css) => ({
    'script[data-play-steps]': { textContent: JSON.stringify(STEPS) },
    '[data-play-clock]': clock,
  }[css] || null),
  querySelectorAll: () => [],
  toggleAttribute: () => {},
  checkVisibility: () => true,
  contains: () => true,
  addEventListener: (name, fn) => { clicks[name] = fn; },
};
global.document = { addEventListener: on, querySelectorAll: () => [root] };
require(MODULE);
fire('DOMContentLoaded');
const atLoad = [...used];
const play = { closest: (css) => (css === '[data-play-do]' ? { dataset: { playDo: 'play' } } : null) };
if (REDUCED) {
  clicks.click({ target: play });
  for (let i = 0; i < 4; i++) { beats[0](); sent.push(clock.textContent); }
}
console.log(JSON.stringify({ atLoad, used, sent }));
"""
)


def _player(reduced: bool) -> dict[str, Any]:
    script = PLAYER.replace("STEPS", json.dumps(STEPS))
    return run(script.replace("REDUCED", json.dumps(reduced)), MODULE=TIMELINE_JS)


def test_reduced_motion_waits_to_be_played_and_then_steps() -> None:
    """Asked for less motion, nothing plays by itself, and playing moves a
    step at a time, with no frame between, until the end."""
    assert _player(reduced=False)["atLoad"] == ["a frame"]
    found = _player(reduced=True)
    assert found["atLoad"] == []
    assert found["used"] == ["every 900 ms", "stopped 7"]
    assert [said.split(" of ")[0] for said in found["sent"]] == [
        "5.00 ms",
        "10.0 ms",
        "31.0 ms",
        "40.0 ms",
    ]


def test_the_starting_speed_plays_the_whole_in_a_few_seconds() -> None:
    """The fastest of the speeds offered that still takes a few seconds: a
    40 ms request at a hundredth of real time; a 2 s one in real time."""
    totals = [40, 300, 500, 2000]
    speeds = [1, 0.2, 0.1, 0.01, 0.001]
    found = call(TIMELINE_JS, f"{totals}.map((t) => c.startingSpeed(t, {speeds}))")
    assert found == [0.01, 0.1, 0.2, 1]


def test_a_scene_shows_from_its_start_until_the_next() -> None:
    """A player in scenes (a replay's levels, one after another): the one
    whose span holds the moment; the end shows the last."""
    scenes = json.dumps(
        [{"key": "server", "at": 0, "ms": 20}, {"key": "auth", "at": 20, "ms": 20}]
    )
    assert call(
        TIMELINE_JS, f"[0, 19.9, 20, 40].map((t) => c.sceneAt({scenes}, t).key)"
    ) == ["server", "server", "auth", "auth"]
    assert call(TIMELINE_JS, "c.sceneAt([], 3)") is None


def test_the_caption_is_the_latest_step_to_start() -> None:
    """What the moment is, in words: the step started last that says one
    (a request's own spans it; each hop in it says its own)."""
    steps = json.dumps(
        [
            {**STEPS[0], "says": "the route"},
            {**STEPS[1], "says": "the query"},
            {**STEPS[2]},
        ]
    )
    assert call(TIMELINE_JS, f"[1, 6, 12].map((t) => c.saysAt({steps}, t))") == [
        "the route",
        "the query",
        "the query",
    ]


def test_a_scenes_clock_is_its_real_time_staged_beats_held() -> None:
    """A scene led by staged beats (``lead``, a replay's way in) counts
    only its real time: held at the start through them, and at the end
    through any after (the way out)."""
    scene = json.dumps({"key": "auth", "at": 10, "lead": 5, "ms": 20})
    assert call(
        TIMELINE_JS, f"[12, 15, 25, 35, 40].map((t) => c.clockOf({scene}, t))"
    ) == [0, 0, 10, 20, 20]
