"""Tests for the type-ahead debouncer.

A search box that fires per keystroke is both wasteful and WRONG: the
answers can land out of order, so the slowest early request paints last
and the view settles on results for a prefix of what was typed. These
cover the quiet-period behaviour and the supersede guard.
"""

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from typing import Any

import pytest

from app.components.frontend.controls.debounce import Debouncer


class FakePage:
    """Minimal stand-in for ``ft.Page.run_task``."""

    def __init__(self) -> None:
        self.tasks: list[asyncio.Task] = []

    def run_task(self, work: Callable[[], Coroutine[Any, Any, None]]) -> asyncio.Task:
        task = asyncio.ensure_future(work())
        self.tasks.append(task)
        return task

    async def settle(self) -> None:
        """Wait for the runs themselves, not a guess at how long they take: a
        busy machine outlasts any short sleep. Shorter than the longest delay
        here, so a run that waited it out is still caught."""
        await asyncio.wait(self.tasks, timeout=2)


@pytest.fixture
def page() -> FakePage:
    return FakePage()


@pytest.fixture
def calls() -> list[str]:
    """What ran, in order (``saying``)."""
    return []


def saying(calls: list[str], label: str) -> Callable[[], Awaitable[None]]:
    async def work() -> None:
        calls.append(label)

    return work


async def test_only_the_last_keystroke_runs(page: FakePage, calls: list[str]) -> None:
    debounce = Debouncer(page, delay=0.01)

    for label in ("s", "st", "sta", "star"):
        debounce.schedule(saying(calls, label))
    await page.settle()

    assert calls == ["star"]  # four keystrokes, one request


async def test_enter_skips_the_wait(page: FakePage, calls: list[str]) -> None:
    # Long enough that a wait would outlast ``settle``.
    Debouncer(page, delay=5).run_now(saying(calls, "ran"))
    await page.settle()

    assert calls == ["ran"]


async def test_enter_mid_typing_drops_the_run_that_was_waiting(
    page: FakePage, calls: list[str]
) -> None:
    debounce = Debouncer(page, delay=0.01)

    debounce.schedule(saying(calls, "typed"))
    debounce.run_now(saying(calls, "entered"))
    await page.settle()

    assert calls == ["entered"]


async def test_in_flight_work_can_tell_it_was_superseded(page: FakePage) -> None:
    """Cancelling stops a PENDING run; nothing un-sends a request already
    in the air. ``is_current`` is how that work bails before painting."""
    debounce = Debouncer(page, delay=0)
    painted: list[str] = []

    async def load(label: str, sequence: int) -> None:
        await asyncio.sleep(0.02)  # the request
        if debounce.is_current(sequence):
            painted.append(label)

    first = debounce.sequence
    page.run_task(lambda: load("stale", first))
    debounce.schedule(lambda: load("fresh", debounce.sequence))
    await page.settle()

    assert painted == ["fresh"]  # the stale response never painted


async def test_a_cancelled_run_never_runs_and_cancelling_again_is_safe(
    page: FakePage, calls: list[str]
) -> None:
    debounce = Debouncer(page, delay=0.01)
    debounce.cancel()  # nothing scheduled
    debounce.schedule(saying(calls, "typed"))
    debounce.cancel()
    debounce.cancel()
    await page.settle()

    assert calls == []
