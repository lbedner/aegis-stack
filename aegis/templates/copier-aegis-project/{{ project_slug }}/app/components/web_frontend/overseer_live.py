"""One fragment of an Overseer page, pushed over SSE while the page is open.

The page connects when it renders and the stream ends after
``MAX_STREAM_SECONDS`` (the browser reconnects), so nothing samples while
nobody is looking. A frame goes out only when the fragment changed. It is
read again on a timer (``fragments_events``, ``LiveBlock.stream``) or,
where what it shows is announced as it changes (``series_changes``: a
sampler's reading, a row saved), as it is (``LiveBlock.pushed``,
``followed``, ``until_done``). A part that is a route of its own is only told
(``rings``), and asks for itself again.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
import contextlib
from contextlib import aclosing
from dataclasses import dataclass
import time
from typing import Annotated, Any

from fastapi import Depends, Query
from fastapi.responses import StreamingResponse
from markupsafe import Markup

from app.core import series, series_changes
from app.core.concurrency import until_closing
from app.core.log import logger
from app.core.series import Sampler
from app.services.system import ui_runtime
from app.services.system.ui_runtime import Chart

from .rendering import fragment, templates, with_query

MAX_STREAM_SECONDS = 300
MACROS = "components/macros/layout.html"  # ``chart_data``, a chart's data
# A comment line this often keeps a quiet pushed stream (``heartbeat``) open,
# and finds a closed tab.
HEARTBEAT_SECONDS = 15.0


def event_stream(events: AsyncIterator[str]) -> StreamingResponse:
    """An SSE response, ended as the server starts shutting down
    (``until_closing``). Who may open one is the Overseer gate's call
    (``overseer_access``), as for every Overseer route."""
    return StreamingResponse(
        until_closing(events),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def fragment_events(
    event: str,
    render: Callable[[], Awaitable[str]],
    interval: float,
    max_frames: int | None = None,
) -> AsyncIterator[str]:
    """``render()`` every ``interval`` seconds, sent as ``event`` in the htmx
    SSE format when it differs from the last one sent."""

    async def one() -> dict[str, str]:
        return {event: await render()}

    return fragments_events(one, interval, max_frames)


@dataclass(frozen=True)
class LiveBlock:
    """A block of a page sent again as it changes (``_live.html``, the
    page's ``live_block``): where its stream is, the event it sends, and
    the template it sends."""

    events: str
    event: str
    body: str

    def _render(
        self, view: Callable[[], Awaitable[dict[str, Any]]]
    ) -> Callable[[], Awaitable[dict[str, str]]]:
        async def render() -> dict[str, str]:
            return {self.event: fragment(self.body, **await view())}

        return render

    def stream(
        self, view: Callable[[], Awaitable[dict[str, Any]]], interval: float
    ) -> Callable[..., AsyncIterator[str]]:  # (max_frames=None)
        """Its stream on a timer: ``body`` over ``view()`` every
        ``interval``, for a view of more than samplers' readings."""

        def events(max_frames: int | None = None) -> AsyncIterator[str]:
            return fragments_events(self._render(view), interval, max_frames)

        return events

    def pushed(
        self,
        view: Callable[[], Awaitable[dict[str, Any]]],
        samplers: Collection[str],
        max_frames: int | None = None,
        *,
        also: Collection[str] = (),
    ) -> AsyncIterator[str]:
        """Its stream with no timer: ``body`` over ``view()`` at once,
        then again each time one of ``samplers`` (kept at full pace) or
        ``also`` (only heard) is read anew and differs
        (``series_changes``); no more often than the samplers read, so a
        burst of changes is one render."""

        return _as_heard(
            self._render(view),
            samplers,
            also,
            rest=series.TICK_SECONDS,
            max_frames=max_frames,
        )


# Where the changes stand before a route reads anything
# (``series_changes.mark``), which what it draws is followed from; and that
# mark again, as the stream following it is asked for.
Marked = Annotated[str, Depends(series_changes.mark)]
Since = Annotated[str, Query(pattern=r"^\d{1,16}(-\d{1,16})?$")]
# A page's event that something it shows changed (``rings``), and that one
# part of it answers by asking for itself again (``hx-trigger="sse:changed"``).
CHANGED = "changed"
# How often at most a part that asks for itself again does.
RINGS_SECONDS = 3.0


def _as_heard(
    render: Callable[[], Awaitable[dict[str, str]]],
    samplers: Collection[str],
    also: Collection[str],
    *,
    rest: float,
    recheck: float | None = None,
    max_frames: int | None = None,
    done: str | None = None,
) -> AsyncIterator[str]:
    """``render()``'s fragments at once, then each time one of these is
    announced (``changes``)."""

    async def frames() -> AsyncIterator[str]:
        # Marked before the first read: a change after it is not missed.
        since = await series_changes.mark()
        async with aclosing(
            series_changes.changes(samplers, since, also, recheck, rest)
        ) as waiting:
            async for sent in fragments_events(
                render, 0, max_frames, done=done, wait=waiting.__anext__
            ):
                yield sent

    return heartbeat(frames())


def followed(
    render: Callable[[], Awaitable[dict[str, str]]],
    names: Collection[str],
    max_frames: int | None = None,
    *,
    rest: float,
    done: str | None = None,
) -> AsyncIterator[str]:
    """Fragments of what is saved (``render()``: html by event name), read
    again as any of ``names`` is announced (at most every ``rest`` seconds,
    and once a quiet ``RECHECK_SECONDS``) and each sent when it changes."""
    return _as_heard(
        render,
        (),
        names,
        rest=rest,
        recheck=series_changes.RECHECK_SECONDS,
        max_frames=max_frames,
        done=done,
    )


def rings(
    names: Collection[str], since: str, rest: float = RINGS_SECONDS
) -> AsyncIterator[str]:
    """``CHANGED`` each time any of ``names`` is announced, from ``since``
    (the mark the page was read at: ``series_changes.mark``), and once a
    quiet ``RECHECK_SECONDS``: a part of a page that reads itself again
    from its own route, told when to."""

    async def frames() -> AsyncIterator[str]:
        recheck = series_changes.RECHECK_SECONDS
        async with aclosing(
            series_changes.changes((), since, names, recheck, rest)
        ) as waiting:
            async for _ in waiting:
                yield frame(CHANGED, CHANGED)

    return heartbeat(frames())


async def fragments_events(
    render: Callable[[], Awaitable[dict[str, str]]],
    interval: float,
    max_frames: int | None = None,
    *,
    done: str | None = None,
    wait: Callable[[], Awaitable[object]] | None = None,
) -> AsyncIterator[str]:
    """Several fragments on one stream (a table and its charts, say):
    ``render()`` gives html by event name, and each event goes out when
    its html differs from the last one sent. A ``render()`` that fails
    sends nothing that round: the page keeps what it shows. A round that
    sends ``done`` is the last (``until_done``). Rounds are ``interval``
    apart, or, given ``wait``, as it returns (a pushed stream, whose
    quiet is ``heartbeat``'s to fill)."""
    last: dict[str, str] = {}
    deadline = time.monotonic() + MAX_STREAM_SECONDS
    frames = 0
    while time.monotonic() < deadline and (max_frames is None or frames < max_frames):
        frames += 1
        try:
            sent = changed_frames(last, await render())
        except Exception as exc:  # noqa: BLE001 - one bad read, not the stream's end
            logger.warning("Overseer stream read failed", error=str(exc))
            sent = []
        for frame in sent:
            yield frame
        if done in last:
            return
        if wait is not None:
            if frames != max_frames:
                await wait()
            continue
        if not sent:
            yield ": unchanged\n\n"
        await asyncio.sleep(interval)


def until_done(
    render: Callable[[], Awaitable[tuple[dict[str, str], bool]]],
    done: str,
    names: Collection[str],
    max_frames: int | None = None,
    *,
    rest: float,
) -> AsyncIterator[str]:
    """``followed``, for something that goes (an agent's run): ``render()``
    gives html by event name and whether it still goes. Once it does not,
    that last time and ``done``, which the page closes its stream on
    (``sse-close``), and nothing more is read."""

    async def one() -> dict[str, str]:
        sent, going = await render()
        return sent if going else sent | {done: "done"}

    return followed(one, names, max_frames, rest=rest, done=done)


def changed_frames(last: dict[str, str], payloads: dict[str, str]) -> list[str]:
    """The htmx SSE frames for the events whose html differs from ``last``
    (the html last sent for each), which it brings up to date."""
    frames = []
    for event, html in payloads.items():
        if last.get(event) == html:
            continue
        last[event] = html
        frames.append(frame(event, html))
    return frames


def frame(event: str, html: str) -> str:
    """One htmx SSE frame: ``html`` as ``event``, a ``data:`` line per line
    (the browser joins them with newlines, so a ``<pre>`` keeps its own)."""
    lines = html.strip().replace("\r", "").split("\n")
    data = "".join(f"data: {line}\n" for line in lines)
    return f"event: {event}\n{data}\n"


# A job on a section: each state pushed as ``JOB_EVENT``, then ``JOB_DONE``,
# which closes the stream; each state rendered in ``JOB_TEMPLATE``.
JOB_EVENT = "job"
JOB_DONE = "job-done"
JOB_TEMPLATE = "pages/overseer/_job.html"


def job_state(
    job: dict[str, Any],
    events: str,
    title: str,
    ended: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """A job as a section shows it: running (``title``, how far its label
    says, the stream ``events`` to follow it on), failed (its error), or
    how it ended, which is the section's to say (``ended`` of its result)."""
    from app.services.system.jobs import progress_of

    status, label = job["status"], job["label"]
    named = {"running": title, "failed": "Failed"}.get(status, "Done")
    view = {"status": status, "title": named, "label": label, "ratio": None}
    if status == "running":
        if found := progress_of(label):
            view["ratio"] = found[0] / max(found[1], 1)
        return view | {"events": events, "event": JOB_EVENT, "done": JOB_DONE}
    if status == "failed":
        return view | {"label": job["error"] or "The job failed", "tone": "error"}
    return view | ended(job["result"] or {})


async def job_frames(
    job_id: str, view: Callable[[dict[str, Any]], dict[str, Any]], reload: Markup
) -> AsyncIterator[str]:
    """A job over SSE, pushed as it changes (the job runner's own updates,
    nothing polled): each state as ``view`` shows it, as ``JOB_EVENT``, the
    last one loading what the job made (``reload``, its hx attributes);
    then ``JOB_DONE``, which closes the stream. Nothing for a job the
    runner does not know."""
    from app.services.system.jobs import get_job_runner

    runner = get_job_runner()
    queue = await runner.subscribe_any(job_id)
    if queue is None:
        return
    async for snapshot in runner.follow(job_id, queue):
        html = fragment(JOB_TEMPLATE, job=view(snapshot), reload=reload)
        yield frame(JOB_EVENT, html)
    yield frame(JOB_DONE, "done")


async def heartbeat(
    frames: AsyncIterator[str], every: float = HEARTBEAT_SECONDS
) -> AsyncIterator[str]:
    """``frames`` (a stream something pushes, not one polled) with a comment
    whenever none comes for ``every`` seconds, so a closed tab is noticed;
    ended after ``MAX_STREAM_SECONDS`` like every other stream."""
    deadline = time.monotonic() + MAX_STREAM_SECONDS
    upcoming = asyncio.ensure_future(anext(frames))
    try:
        while time.monotonic() < deadline:
            done, _ = await asyncio.wait({upcoming}, timeout=every)
            if not done:
                yield ": heartbeat\n\n"
                continue
            try:
                yield upcoming.result()
            except StopAsyncIteration:
                return
            upcoming = asyncio.ensure_future(anext(frames))
    finally:
        # The pending read is cancelled and finished before the stream is
        # closed: an async generator cannot close mid-read.
        upcoming.cancel()
        with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration):
            await upcoming
        await frames.aclose()  # type: ignore[attr-defined]


def chart_panel(
    prefix: str,
    charts: list[dict[str, Any]],
    seconds: int,
    events: str,
    windows: tuple[tuple[int, str], ...],
) -> dict[str, Any]:
    """A page's live charts as its ``live_charts`` macro draws them: each
    chart with its id (``prefix``-key, its stream event too), the range
    chips (``windows``) over ``seconds``, and the stream (``events``) over
    that window."""
    return {
        "charts": [chart | {"id": f"{prefix}-{chart['key']}"} for chart in charts],
        "windows": windows,
        "window": seconds,
        "events": with_query(events, window=str(seconds)),
    }


def chart_frames(
    prefix: str,
    charts: list[dict[str, Any]],
    held: dict[str, tuple[list[str], int]],
) -> dict[str, str]:
    """Each chart's frame for a live stream, by its event (``chart_panel``'s
    id): whole at first and when its lines change, and after that only its
    new points (``series.since``). ``held``: each chart's lines and the
    newest time sent, which the page now has; kept across frames."""
    chart_data = templates.env.get_template(MACROS).module.chart_data  # type: ignore[attr-defined]
    sent = {}
    for chart in charts:
        event, data = f"{prefix}-{chart['key']}", chart["data"]
        lines = [line["label"] for line in data["series"]]
        if event in held and held[event][0] == lines:
            data = series.since(data, held[event][1])
        if data["labels"]:
            held[event] = (lines, data["labels"][-1])
        sent[event] = str(chart_data(event, data))
    return sent


Drawn = list[dict[str, Any]] | None


def live_events(
    prefix: str,
    read: Callable[[bool], Awaitable[tuple[dict[str, str], Drawn]]],
    window: int,
    max_frames: int | None = None,
) -> AsyncIterator[str]:
    """A page's live parts and its charts on one stream, each sent again
    only when it changes: ``read(draw)`` gives the parts' html by event and,
    asked to draw, its charts (``chart_panel``'s, by ``prefix``). A long
    window's charts are drawn again only when its tier moves
    (``series.Redraw``), and sent whole, then only their new points
    (``chart_frames``)."""
    held: dict[str, tuple[list[str], int]] = {}
    redraw = series.Redraw(window)

    async def frame() -> dict[str, str]:
        sent, drawn = await read(redraw.due())
        return sent if drawn is None else sent | chart_frames(prefix, drawn, held)

    return fragments_events(frame, series.TICK_SECONDS, max_frames)


@dataclass(frozen=True)
class ServerPage:
    """A server-of-yours page's live Overview (the speech and hearing
    servers'): its sampler's last reading through ``view`` into ``body``,
    and its charts, at first load and over SSE. ``event`` names both the
    stream's event and the page's ``#id`` (``_server_overview.html``)."""

    sampler: Sampler
    charts: tuple[Chart, ...]
    event: str
    body: str
    events: str
    windows: tuple[tuple[int, str], ...]
    view: Callable[[Any], dict[str, Any]]

    async def overview(self, reading: Any, window: str | None) -> dict[str, Any]:
        """The Overview's context for ``reading``, its charts over ``window``."""
        seconds = series.window_of(window, self.windows)
        charts = await ui_runtime.draw(self.charts, seconds)
        return self.view(reading) | {
            "server_event": self.event,
            "server_body": self.body,
            "server_charts": chart_panel(
                self.event, charts, seconds, self.events, self.windows
            ),
        }

    def stream(
        self, window: int = series.DEFAULT_WINDOW, max_frames: int | None = None
    ) -> AsyncIterator[str]:
        """The Overview's live part and each chart over SSE (``live_events``)."""

        async def read(draw: bool) -> tuple[dict[str, str], Drawn]:
            reading = await series.reading(self.sampler)
            sent = (
                {}
                if reading is None
                else {self.event: fragment(self.body, **self.view(reading))}
            )
            drawn = await ui_runtime.draw(self.charts, window) if draw else None
            return sent, drawn

        return live_events(self.event, read, window, max_frames)
