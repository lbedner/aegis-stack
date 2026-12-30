"""Something saved, announced (``app.core.series_changes``): what a page
that is open waits on, in place of asking again on a timer."""

import asyncio

import pytest

from app.core import series, series_changes
from app.core.redis_streams import START


async def test_changes_are_the_named_samplers_read_anew_kept_at_full_pace() -> None:
    """One only heard (``also``: a row's container memory) is left at its
    own pace: Docker is not read every second for an open page."""
    mark = await series_changes.mark()
    waiting = series_changes.changes({"speech"}, mark, also={"containers"})
    for name in ("keyspace", "containers", "speech"):
        await series_changes.announce(name)

    assert await anext(waiting) == {"containers", "speech"}
    assert await series.watched("speech")
    assert not await series.watched("containers")
    await waiting.aclose()


async def test_a_burst_is_one_read() -> None:
    """What is announced while a page rests is in the read that follows,
    not one of its own after it."""
    waiting = series_changes.changes(
        (), await series_changes.mark(), also={"runs"}, recheck=0.05, rest=0.05
    )
    await series_changes.announce("runs")
    first = asyncio.ensure_future(anext(waiting))
    await asyncio.sleep(0.01)
    await series_changes.announce("runs")

    assert await first == {"runs"}
    assert await anext(waiting) == set()
    await waiting.aclose()


async def test_a_change_nobody_could_be_told_of_is_still_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row is saved by then: Redis not answering costs the page its
    ring, never the save, and a page opened meanwhile hears from the start."""

    class _Down:
        async def announce(self, name: str) -> None:
            raise ConnectionError("no redis")

        async def mark(self) -> str:
            raise ConnectionError("no redis")

    monkeypatch.setattr(series, "get_store", lambda: _Down())

    await series_changes.announce("runs")
    assert await series_changes.mark() == START


async def test_what_is_never_announced_here_is_looked_at_again() -> None:
    """A stack without Redis does not hear another process: a quiet wait
    ends by itself, naming nothing."""
    waiting = series_changes.changes(
        (), await series_changes.mark(), also={"runs"}, recheck=0.0
    )
    assert await anext(waiting) == set()
    await waiting.aclose()


@pytest.mark.parametrize("ahead", ["7", "7-0"])
async def test_a_mark_from_before_a_restart_still_hears_the_next_change(
    ahead: str,
) -> None:
    """A page kept open over a restart marks where the last process was:
    this one, counting from zero, is behind it."""
    waiting = series_changes.changes((), ahead, also={"runs"})
    await series_changes.announce("runs")
    assert await anext(waiting) == {"runs"}
    await waiting.aclose()
