"""Running independent work concurrently, with a ceiling (``fanout``),
CPU work off the event loop (``cpu_bound``), work not waited for
(``background``), a stream that ends as the server starts shutting
down (``until_closing``), one whose silences are named
(``announce_waiting``), one with what is told meanwhile
(``interleave``), and a subprocess stopped (``stop_process``).

The slow thing in this stack is rarely the server and rarely the event
loop. It is a ``for`` loop over items that do not depend on each other,
each one waiting on a network call or a subprocess while the next one
waits its turn.

``asyncio.gather`` is the answer to that, but used bare it gets three
things wrong often enough to be worth wrapping once:

* **No ceiling.** A 500-page document becomes 500 concurrent OCR
  subprocesses, or 500 requests at a provider that rate-limits at ten.
* **First failure cancels the batch.** ``return_exceptions=True`` fixes
  that, and is easy to forget.
* **Results come back positionally**, which is right, but only if every
  caller remembers to keep the inputs aligned.

So: one spelling, and the concurrency limit is a parameter rather than a
thing each call site reinvents.
"""

from __future__ import annotations

import asyncio
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Coroutine,
    Iterable,
    Sequence,
)
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import contextlib
import contextvars
from dataclasses import dataclass
import multiprocessing
import signal
import threading
import time
from types import FrameType
from typing import Any, NamedTuple, TypeVar
import weakref

from app.core.log import logger

T = TypeVar("T")
R = TypeVar("R")
U = TypeVar("U")

# Enough to hide latency, small enough that a provider does not notice.
# Every caller should pass its own; this is what to use when there is no
# reason to think otherwise.
DEFAULT_LIMIT = 8


class Outcome(NamedTuple):
    """What one item produced: a value, or the exception it raised.

    Explicit rather than a bare ``value | Exception`` union, because the
    union makes ``isinstance`` checks the caller's problem and reads
    identically whether or not they remembered to write one.
    """

    value: object
    error: BaseException | None

    @property
    def ok(self) -> bool:
        return self.error is None


async def fanout(
    fn: Callable[[T], Awaitable[R]],
    items: Iterable[T],
    *,
    limit: int = DEFAULT_LIMIT,
) -> list[Outcome]:
    """Run ``fn`` over ``items``, at most ``limit`` at a time.

    Results come back in input order, not completion order. A failing
    item is an ``Outcome`` carrying its exception; the rest still run.
    ``CancelledError`` is not caught - a cancelled batch stays cancelled.

    ``fn`` must be a coroutine function. Wrap blocking I/O in
    ``asyncio.to_thread`` and CPU work in ``cpu_bound`` at the call site,
    where it is obvious that a thread or a process is involved.
    """
    if limit < 1:
        raise ValueError(f"limit must be at least 1, got {limit}")
    gate = asyncio.Semaphore(limit)
    listed: Sequence[T] = list(items)

    async def guarded(item: T) -> Outcome:
        async with gate:
            try:
                return Outcome(await fn(item), None)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - surfaced, not swallowed
                return Outcome(None, exc)

    if not listed:
        return []
    return list(await asyncio.gather(*(guarded(item) for item in listed)))


# One process per worker process, made on first use, so a process that
# forks (dramatiq, uvicorn workers) makes its own after the fork. Spawned,
# never forked: before 3.14 Linux forks by default, unsafe from a process
# already running threads.
_cpu_pool: ProcessPoolExecutor | None = None


async def cpu_bound(fn: Callable[..., R], *args: object) -> R:
    """Run CPU-bound ``fn(*args)`` in a process of its own, one at a time.

    A coroutine doing CPU work never awaits, so it holds the event loop
    until it finishes, and everything else on the loop waits: a worker's
    other tasks, its claim keep-alive, its heartbeat and its runtime
    report. A thread is not enough: pure Python work in it shares the
    loop's GIL, so every await on the loop waits out the switch interval
    (a Redis call goes from a fraction of a millisecond to ten or more),
    which starved arq's poll loop until its health key lapsed. ``fn`` and
    ``args`` are pickled across, so ``fn`` is a module-level function.
    """
    # ponytail: a cancelled caller leaves its piece running in the process,
    # and later calls wait behind it; terminate the process and drop the
    # pool on CancelledError if abandoned work starts to hold calls up.
    global _cpu_pool
    if _cpu_pool is None:
        _cpu_pool = ProcessPoolExecutor(
            1, mp_context=multiprocessing.get_context("spawn")
        )
    try:
        return await asyncio.get_running_loop().run_in_executor(_cpu_pool, fn, *args)
    except BrokenProcessPool:
        _cpu_pool = None  # its process died (OOM): the next call makes a new one
        raise


def once(build: Callable[[], R]) -> Callable[[], R]:
    """``build``'s result, built once a process. ``functools.cache`` lets
    two threads that ask before the first build ends each run it; here the
    second waits on that build and takes its result."""
    lock = threading.Lock()
    built: list[R] = []

    def result() -> R:
        with lock:
            if not built:
                built.append(build())
            return built[0]

    return result


# Work in flight that no one waits for, held so none is collected first;
# and of it, what must finish before the process ends (``finish``).
_background: set[asyncio.Task[Any]] = set()
_finishing: set[asyncio.Task[Any]] = set()


def background(
    work: Coroutine[object, object, object], *, finish: bool = False
) -> asyncio.Task[Any]:
    """Run ``work`` without waiting for it. The loop keeps only a weak
    reference to a task, so it is held here until it ends; a failure is
    logged, never left as "exception was never retrieved". ``finish``:
    shutdown waits for it rather than cancel it (an audit row)."""
    task = asyncio.create_task(work)
    _background.add(task)
    if finish:
        _finishing.add(task)
    task.add_done_callback(_ended)
    return task


async def settle(timeout: float | None = None) -> None:
    """Wait for the work that must finish, at most ``timeout`` seconds."""
    if _finishing:
        await asyncio.wait(_finishing, timeout=timeout)


async def drain(timeout: float) -> None:
    """At shutdown: let the work that must finish have ``timeout`` seconds
    (``settle``), then cancel the rest still in flight and give it as long
    to finish its own cleanup. Every process ends through here: the
    webserver's shutdown, a CLI command, a worker, the scheduler."""
    await settle(timeout)
    tasks = list(_background)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=timeout)
        await settle(timeout)  # what they started, as they were cancelled


def _ended(task: asyncio.Task[Any]) -> None:
    _background.discard(task)
    _finishing.discard(task)
    if not task.cancelled() and (error := task.exception()) is not None:
        logger.error("Background task failed", task=task.get_name(), exc_info=error)


# Set on each loop as the server starts shutting down (``watch_shutdown``):
# a stream that would stay open ends then, rather than be cut at the
# server's grace timeout (and logged as an error) on every reload.
_closing: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Event] = (
    weakref.WeakKeyDictionary()
)
_watched: asyncio.AbstractEventLoop | None = None
_watching = False


def closing() -> asyncio.Event:
    """This loop's "the server is shutting down"."""
    return _closing.setdefault(asyncio.get_running_loop(), asyncio.Event())


def watch_shutdown() -> None:
    """Set ``closing`` on the signals that stop the server, then pass each
    to the handler it had: uvicorn's, which starts the shutdown. Called as
    the app starts, after the server has put its own in place; a server
    that takes its signals outside Python (granian) never reaches it."""
    global _watched, _watching
    if threading.current_thread() is not threading.main_thread():
        return
    _watched = asyncio.get_running_loop()
    if _watching:
        return
    _watching = True
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, _stopping(signal.getsignal(number)))


def _stopping(before: object) -> Callable[[int, FrameType | None], None]:
    def handler(number: int, frame: FrameType | None) -> None:
        if _watched is not None and not _watched.is_closed():
            _watched.call_soon_threadsafe(lambda: closing().set())
        if callable(before):
            before(number, frame)
        elif before == signal.SIG_DFL:
            signal.signal(number, signal.SIG_DFL)
            signal.raise_signal(number)

    return handler


async def until_closing(events: AsyncIterator[T]) -> AsyncIterator[T]:
    """``events`` until the server starts shutting down (``closing``): the
    stream then ends cleanly, and its client reconnects to the next one."""
    stop = asyncio.ensure_future(closing().wait())
    step: asyncio.Future[T] | None = None
    try:
        while True:
            step = asyncio.ensure_future(anext(events))
            await asyncio.wait({step, stop}, return_when=asyncio.FIRST_COMPLETED)
            if not step.done():
                return
            try:
                item = step.result()
            except StopAsyncIteration:
                return
            yield item
    finally:
        stop.cancel()
        # The read still waiting (closing, or the client gone) ends first:
        # a stream cannot be closed while it is being read.
        if step is not None and not step.done():
            step.cancel()
            with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
                await step
        if isinstance(events, AsyncGenerator):
            await events.aclose()


# A stream gone quiet, named (``announce_waiting``). Between a chat stream's
# first frame and its first token nothing is sent, so a local model loading
# for forty seconds looked exactly like a hang. Not a heartbeat (one ticks
# regardless, and a stream that is answering has nothing to explain): this
# is silence, named, only while it lasts. The SSE event a caller sends for
# one is ``waiting``.
# Long enough that an answering stream never trips it, short enough that
# a stalled one is named before someone decides the app is broken.
QUIET_SECONDS = 2.0


@dataclass(frozen=True)
class Waiting:
    """``seconds`` of silence since the last item (not since the stream
    opened: a pause mid-answer reports its own length), and why, when the
    caller's explainer could say."""

    seconds: int
    reason: str | None = None


async def announce_waiting(
    source: AsyncIterator[T],
    *,
    every: float = QUIET_SECONDS,
    explain: Callable[[], Coroutine[object, object, str | None]] | None = None,
    live: Callable[[], str | None] | None = None,
) -> AsyncIterator[T | Waiting]:
    """Pass ``source`` through, yielding a ``Waiting`` every ``every``
    seconds it is quiet. What the source raises is raised here.

    ``explain`` is asked once per quiet stretch, in the source's own
    context (so it reads what the source has set by then, the turn's
    model), and one that fails is no reason: a missing reason must never
    turn a slow answer into a failed one. ``live`` is read at every tick
    and, while it has words, says them instead: a reason that moves
    within the stretch (a prompt being read), kept for it by whoever
    hears of it, so reading it does no I/O.

    Each step runs as a task, so a timeout ends the wait and not the step;
    every step shares one context, so a ContextVar the source sets while
    producing one item can be reset while producing a later one. Closed
    early (Stop, a closed tab), the step in flight is cancelled with it.
    """
    stepping = source.__aiter__()

    async def step() -> T:
        return await stepping.__anext__()

    context = contextvars.copy_context()
    loop = asyncio.get_running_loop()
    since = time.monotonic()
    pending: asyncio.Task[T] | None = None
    try:
        while True:
            pending = loop.create_task(step(), context=context)
            reason: str | None = None
            asked = False
            while True:
                try:
                    item = await asyncio.wait_for(asyncio.shield(pending), every)
                except TimeoutError:
                    if explain is not None and not asked:
                        asked = True
                        try:
                            reason = await loop.create_task(explain(), context=context)
                        except Exception:  # noqa: BLE001 - see the docstring
                            reason = None
                    said = (live() if live is not None else None) or reason
                    yield Waiting(seconds=int(time.monotonic() - since), reason=said)
                    continue
                except StopAsyncIteration:
                    return
                break
            since = time.monotonic()
            yield item
    finally:
        if pending is not None and not pending.done():
            pending.cancel()


async def interleave(
    source: AsyncIterator[T], told: asyncio.Queue[U]
) -> AsyncIterator[T | U]:
    """``source`` passed through, with what is put on ``told`` meanwhile as
    it is put: what a step tells while the source waits on it (a script's
    reads, while its tool call runs), not once the step is done. An item
    and what is told as it arrives: the item first (the script, then its
    reads). Nothing told is dropped. Every step shares one context, as in
    ``announce_waiting``."""
    stepping = source.__aiter__()

    async def step() -> T:
        return await stepping.__anext__()

    context = contextvars.copy_context()
    loop = asyncio.get_running_loop()
    pending: asyncio.Task[T] | None = None
    try:
        while True:
            pending = loop.create_task(step(), context=context)
            after: list[U] = []
            while not pending.done():
                heard = loop.create_task(told.get())
                await asyncio.wait(
                    {pending, heard}, return_when=asyncio.FIRST_COMPLETED
                )
                if not heard.done():
                    heard.cancel()
                elif pending.done():
                    after.append(heard.result())
                else:
                    yield heard.result()
            try:
                item = pending.result()
            except StopAsyncIteration:
                for late in (*after, *_emptied(told)):
                    yield late
                return
            yield item
            for late in after:
                yield late
    finally:
        if pending is not None and not pending.done():
            pending.cancel()


def _emptied(queue: asyncio.Queue[U]) -> list[U]:
    """What is left on ``queue``, taken off it."""
    left: list[U] = []
    while not queue.empty():
        left.append(queue.get_nowait())
    return left


async def stop_process(process: asyncio.subprocess.Process, seconds: float) -> None:
    """End ``process``: asked to, then killed once ``seconds`` have passed."""
    if process.returncode is not None:
        return
    process.terminate()
    try:
        async with asyncio.timeout(seconds):
            await process.wait()
    except TimeoutError:
        process.kill()
        await process.wait()
