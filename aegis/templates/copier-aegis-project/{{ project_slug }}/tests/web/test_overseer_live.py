"""The Overseer's live streams (``overseer_live``): the frame encoding every
stream shares, and the heartbeat a pushed stream (Logs) rides on."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest

from app.components.web_frontend import overseer_live
from app.core import series
from tests.web.overseer import frame_html, sent_events


def test_a_frame_is_its_html_a_data_line_per_line_under_its_event() -> None:
    """The browser joins the lines with newlines: a ``<pre>`` keeps its own."""
    sent = overseer_live.frame("job", "<pre>a\r\nb</pre>\n")
    assert sent == "event: job\ndata: <pre>a\ndata: b</pre>\n\n"
    assert frame_html(sent) == "<pre>a\nb</pre>"


async def _quiet() -> AsyncIterator[str]:
    """A stream with nothing to say yet (no new log lines)."""
    await asyncio.sleep(3600)
    yield "never"


async def test_a_quiet_stream_gets_heartbeats_and_closes_cleanly() -> None:
    """A tab closing mid-wait closes the stream without an error (its
    pending read is cancelled first)."""
    stream = overseer_live.heartbeat(_quiet(), every=0.01)
    assert await anext(stream) == ": heartbeat\n\n"
    await stream.aclose()  # type: ignore[attr-defined]


async def test_a_stream_passes_its_frames_through_and_ends() -> None:
    async def two() -> AsyncIterator[str]:
        yield "a"
        yield "b"

    assert [f async for f in overseer_live.heartbeat(two(), every=5)] == ["a", "b"]


async def test_a_failed_read_sends_nothing_and_the_stream_goes_on() -> None:
    """A read that fails (Redis down a moment) leaves the page showing what
    it had: no empty frame that would wipe the section, no ended stream."""
    reads = iter(["<p>a</p>", None, "<p>a</p>", "<p>b</p>"])

    async def render() -> str:
        html = next(reads)
        if html is None:
            raise ConnectionError("redis down")
        return html

    sent = await sent_events(
        overseer_live.fragment_events("x", render, 0, max_frames=4)
    )
    assert sent == [
        overseer_live.frame("x", "<p>a</p>"),
        overseer_live.frame("x", "<p>b</p>"),
    ]


async def test_a_pushed_block_goes_on_past_a_read_that_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cache or database that blinks is one frame not sent, as on a
    timer stream; the next change still reaches the page."""
    monkeypatch.setattr(series, "TICK_SECONDS", 0.0)
    monkeypatch.setattr(overseer_live, "fragment", lambda body, **found: found["said"])
    reads: list[Any] = [RuntimeError("the cache did not answer"), {"said": "up"}]

    async def view() -> dict[str, Any]:
        if isinstance(found := reads.pop(0), Exception):
            raise found
        return found

    stream = overseer_live.LiveBlock("/events", "block", "body").pushed(view, {"a"})
    upcoming = asyncio.ensure_future(anext(stream))
    await asyncio.sleep(0.01)  # the first read has failed; it waits

    await series.get_store().announce("a")

    assert frame_html(await asyncio.wait_for(upcoming, 5)) == "up"
    await stream.aclose()  # type: ignore[attr-defined]
