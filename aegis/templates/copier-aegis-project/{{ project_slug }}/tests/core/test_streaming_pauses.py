"""A quiet stream is not a broken one: it says so while it is quiet.

Between the first frame and the first token a stream can send nothing for
tens of seconds (a local model loading), which looks exactly like a hang.
``announce_waiting`` names the silence, over any async iterator, and only
while it lasts: a stream that is answering has nothing to explain.
"""

import asyncio
from collections.abc import AsyncIterator
import contextvars
from types import SimpleNamespace
from typing import Any

import pytest

from app.core import concurrency
from app.core.concurrency import Waiting, announce_waiting, interleave


async def _quiet(delay: float, *items: str) -> AsyncIterator[str]:
    """A source that stalls before its first item."""
    await asyncio.sleep(delay)
    for item in items:
        yield item


async def _all(source: AsyncIterator[object]) -> list[object]:
    return [item async for item in source]


async def _waits(count: int, **how: Any) -> list[Waiting]:
    """The first ``count`` pauses of a stream that stays quiet until they
    are read, however slow the machine."""
    read = asyncio.Event()

    async def source() -> AsyncIterator[str]:
        await read.wait()
        yield "hi"

    waits: list[Waiting] = []
    async for item in announce_waiting(source(), every=0.05, **how):
        if isinstance(item, Waiting):
            waits.append(item)
        if len(waits) == count:
            read.set()
    return waits[:count]


class TestASilentStreamSaysSo:
    async def test_a_stall_before_the_first_item_is_announced(self) -> None:
        out = await _all(announce_waiting(_quiet(0.25, "hello"), every=0.05))

        assert any(isinstance(f, Waiting) for f in out)
        assert out[-1] == "hello"

    async def test_a_stream_that_never_stalls_is_left_alone(self) -> None:
        assert await _all(announce_waiting(_quiet(0, "a", "b"), every=5)) == [
            "a",
            "b",
        ]

    async def test_the_wait_is_measured_from_the_last_item(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mid-stream pause reports its own length, not the stream's age:
        after a first item that took two seconds, it starts again at 0."""
        clock = SimpleNamespace(now=0.0)
        monkeypatch.setattr(
            concurrency, "time", SimpleNamespace(monotonic=lambda: clock.now)
        )
        paused = asyncio.Event()

        async def slow_then_a_pause() -> AsyncIterator[str]:
            clock.now += 2
            yield "a"
            await paused.wait()
            yield "b"

        out: list[object] = []
        async for item in announce_waiting(slow_then_a_pause(), every=0.05):
            out.append(item)
            if isinstance(item, Waiting):
                paused.set()

        assert out[0] == "a" and out[-1] == "b"
        assert isinstance(out[1], Waiting) and out[1].seconds == 0

    async def test_an_empty_stream_ends(self) -> None:
        async def nothing() -> AsyncIterator[str]:
            return
            yield  # pragma: no cover

        assert await _all(announce_waiting(nothing(), every=5)) == []

    async def test_the_source_failure_is_the_callers_to_see(self) -> None:
        async def breaks() -> AsyncIterator[str]:
            yield "a"
            raise RuntimeError("provider said no")

        with pytest.raises(RuntimeError, match="provider said no"):
            await _all(announce_waiting(breaks(), every=5))

    async def test_a_reader_that_goes_away_stops_the_item_in_flight(self) -> None:
        """Stop, or a closed tab: the wait is abandoned and so is the work
        it was waiting on, or the model call runs on for no one."""
        stopped = asyncio.Event()

        async def slow() -> AsyncIterator[str]:
            try:
                await asyncio.sleep(5)
                yield "late"
            finally:
                stopped.set()

        stream = announce_waiting(slow(), every=0.05)
        assert isinstance(await anext(stream), Waiting)
        await stream.aclose()

        await asyncio.wait_for(stopped.wait(), timeout=1)


class TestAPauseCanSayWhy:
    async def test_the_explainer_is_asked_once_per_quiet_stretch(self) -> None:
        asked = 0

        async def explain() -> str:
            nonlocal asked
            asked += 1
            return "loading"

        waits = await _waits(2, explain=explain)

        assert asked == 1
        assert all(w.reason == "loading" for w in waits)

    async def test_a_live_reason_is_read_on_every_tick(self) -> None:
        """A reason that moves while the stretch lasts (a prompt being
        read) is read at each tick and wins over the stretch's; once it has
        nothing to say, the stretch's reason is back."""
        reads = iter(["read 1", "read 2"])

        async def explain() -> str:
            return "thinking"

        waits = await _waits(3, explain=explain, live=lambda: next(reads, None))

        assert [w.reason for w in waits] == ["read 1", "read 2", "thinking"]

    async def test_an_explainer_that_fails_does_not_fail_the_turn(self) -> None:
        async def explain() -> str:
            raise RuntimeError("the engine is not listening")

        out = await _all(
            announce_waiting(_quiet(0.15, "hi"), every=0.05, explain=explain)
        )

        assert out[-1] == "hi"
        assert all(f.reason is None for f in out if isinstance(f, Waiting))

    async def test_the_explainer_sees_what_the_source_set(self) -> None:
        """What the turn knows by now (its model) is the explainer's to read."""
        model: contextvars.ContextVar[str] = contextvars.ContextVar("model")

        async def source() -> AsyncIterator[str]:
            model.set("qwen")
            await asyncio.sleep(0.15)
            yield "hi"

        async def explain() -> str:
            return model.get("unknown")

        out = await _all(announce_waiting(source(), every=0.05, explain=explain))

        assert {f.reason for f in out if isinstance(f, Waiting)} == {"qwen"}


class TestTheSourceKeepsItsContext:
    async def test_a_contextvar_set_and_reset_across_items_survives(self) -> None:
        """Each step runs in one context, so a token set while producing
        one item resets while producing a later one."""
        var: contextvars.ContextVar[str] = contextvars.ContextVar("probe")

        async def sets_then_resets() -> AsyncIterator[str]:
            token = var.set("in-flight")
            yield "first"
            await asyncio.sleep(0.15)
            yield "second"
            var.reset(token)
            yield "third"

        out = [
            f
            for f in await _all(announce_waiting(sets_then_resets(), every=0.05))
            if not isinstance(f, Waiting)
        ]

        assert out == ["first", "second", "third"]


class TestWhatIsToldMeanwhile:
    """What a step tells while the source waits on it (a script's reads,
    while its tool call runs) comes as it is told, not after the step."""

    async def test_it_comes_while_the_source_is_still_waiting(self) -> None:
        told: asyncio.Queue[str] = asyncio.Queue()
        released = asyncio.Event()

        async def step() -> AsyncIterator[str]:
            told.put_nowait("ledger")
            await released.wait()
            yield "done"

        seen: list[str] = []
        async with asyncio.timeout(5):
            async for item in interleave(step(), told):
                seen.append(item)
                released.set()

        assert seen == ["ledger", "done"]

    async def test_nothing_told_is_dropped_and_its_order_holds(self) -> None:
        """Told as the source ends, it still comes."""
        told: asyncio.Queue[str] = asyncio.Queue()

        async def step() -> AsyncIterator[str]:
            yield "script"
            told.put_nowait("ledger")
            told.put_nowait("accounts")

        assert await _all(interleave(step(), told)) == ["script", "ledger", "accounts"]

    async def test_an_item_comes_before_what_is_told_as_it_arrives(self) -> None:
        """The turn runs ahead of its reader: a script's read can be told
        in the same moment its script's event arrives, and the script is
        still shown first."""
        told: asyncio.Queue[str] = asyncio.Queue()

        async def step() -> AsyncIterator[str]:
            told.put_nowait("ledger")
            yield "script"

        assert await _all(interleave(step(), told)) == ["script", "ledger"]

    async def test_the_source_keeps_its_context(self) -> None:
        var: contextvars.ContextVar[str] = contextvars.ContextVar("v", default="")

        async def source() -> AsyncIterator[str]:
            token = var.set("set")
            yield "a"
            var.reset(token)  # raises in a context other than the one set in
            yield "b"

        assert await _all(interleave(source(), asyncio.Queue())) == ["a", "b"]
