"""A page's logs (``ui_logs``), as Overseer shows them in htmx and Flet
alike: every container's lines merged by time, JSON lines read as level,
event and fields, a traceback folded into the line it belongs to, the
level / text / time filters, and following new lines as they come."""

from collections.abc import Awaitable, Callable
import json
from typing import Any

import pytest
from starlette.datastructures import QueryParams

from app.core import runtime
from app.core.runtime import LogLine
from app.services.system import ui_logs
from tests._fake_runtime import (
    REDIS,
    STOPPED,
    WORKER,
    FakeRuntime,
    log_line,
    use_runtime,
)

SYSTEM, MEDIA = WORKER.name, STOPPED.name  # the worker page's two containers


def _json(level: str, event: str) -> str:
    return json.dumps({"level": level, "event": event})


@pytest.fixture
def cache_lines(monkeypatch: pytest.MonkeyPatch) -> Callable[..., Awaitable[Any]]:
    """The cache's page, its one container having said these lines, a second
    apart, as ``query`` asks for them."""

    async def read(*said: str, query: str = "", **options: Any) -> dict[str, Any]:
        lines = {REDIS.name: [log_line(i, text) for i, text in enumerate(said, 1)]}
        use_runtime(monkeypatch, FakeRuntime(REDIS, lines=lines))
        return await ui_logs.recent(["redis"], QueryParams(query), **options)

    return read


def _messages(view: dict[str, Any]) -> list[tuple[str, str]]:
    return [(row["instance"], row["message"]) for row in view["lines"]]


async def test_every_containers_lines_merge_by_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = {SYSTEM: [log_line(1, "a"), log_line(3, "c")], MEDIA: [log_line(2, "b")]}
    use_runtime(monkeypatch, FakeRuntime(WORKER, STOPPED, lines=lines))
    view = await ui_logs.recent(["worker"], {"order": "asc"})
    assert _messages(view) == [(SYSTEM, "a"), (MEDIA, "b"), (SYSTEM, "c")]
    assert view["lines"][0]["at"] == "20:45:01"


@pytest.mark.parametrize(
    ("query", "shown"),
    [
        ("", ["second", "first"]),
        ("order=asc", ["first", "second"]),
        ("order=x", ["second", "first"]),
    ],
)
async def test_the_newest_line_comes_first_unless_asked_otherwise(
    cache_lines: Callable[..., Awaitable[Any]], query: str, shown: list[str]
) -> None:
    view = await cache_lines("first", "second", query=query)

    assert [row["message"] for row in view["lines"]] == shown


async def test_a_json_line_reads_as_level_event_and_fields(
    cache_lines: Callable[..., Awaitable[Any]],
) -> None:
    record = {
        "level": "error",
        "event": "Payment failed",
        "order": 7,
        "exception": 'Traceback (most recent call last):\n  File "pay.py"\nValueError: x',
    }
    (row,) = (await cache_lines(json.dumps(record)))["lines"]
    assert (row["level"], row["message"]) == ("error", "Payment failed")
    assert row["fields"] == [("order", "7")]
    assert "ValueError: x" in row["trace"]


async def test_a_plain_traceback_folds_into_its_line(
    cache_lines: Callable[..., Awaitable[Any]],
) -> None:
    raw = [
        "ERROR: Exception in ASGI application",
        "Traceback (most recent call last):",
        '  File "app/main.py", line 3, in handler',
        "    raise ValueError('boom')",
        "ValueError: boom",
        "INFO: next request",
    ]
    first, second = (await cache_lines(*raw, query="order=asc"))["lines"]
    assert first["message"] == "Exception in ASGI application"
    assert (
        'File "app/main.py"' in first["trace"] and "ValueError: boom" in first["trace"]
    )
    assert (second["message"], second["trace"]) == ("next request", None)


@pytest.mark.parametrize(
    ("query", "shown"),
    [
        # Exactly the levels picked, not that level and worse.
        ("level=warning", ["Slow query"]),
        ("level=info&level=error", ["Started", "Query failed"]),
        (f"level={ui_logs.NO_LEVEL}", ["plain text with no level"]),
        ("q=QUERY", ["Slow query", "Query failed"]),
    ],
)
async def test_the_level_and_text_filters_narrow_the_lines(
    cache_lines: Callable[..., Awaitable[Any]], query: str, shown: list[str]
) -> None:
    view = await cache_lines(
        _json("info", "Started"),
        _json("warning", "Slow query"),
        _json("error", "Query failed"),
        "plain text with no level",
        query=f"{query}&order=asc",
    )

    assert [row["message"] for row in view["lines"]] == shown


async def test_the_window_reads_from_its_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """All reads from the container's start."""
    fake = use_runtime(monkeypatch, FakeRuntime(REDIS))
    await ui_logs.recent(["redis"], {"window": "3600"})
    await ui_logs.recent(["redis"], {"window": str(ui_logs.ALL)})
    (_, _, hour), (_, _, everything) = fake.logged
    assert hour is not None and everything is None


async def test_without_a_container_it_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS, backend_name="none"))
    view = await ui_logs.recent(["redis"], {})
    assert view["lines"] == [] and "aegis add deploy" in view["note"]


async def test_following_merges_the_containers_and_folds_tracebacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    followed = {
        SYSTEM: [
            log_line(1, "Task failed"),
            log_line(1, "Traceback (most recent call last):"),
            log_line(1, "ValueError: boom"),
        ],
        MEDIA: [log_line(2, "Media ready")],
    }
    use_runtime(monkeypatch, FakeRuntime(WORKER, STOPPED, followed=followed))
    rows = [row async for batch in ui_logs.follow(["worker"], {}) for row in batch]
    failed = next(row for row in rows if row["message"] == "Task failed")
    assert "ValueError: boom" in failed["trace"]
    assert sorted(row["message"] for row in rows) == ["Media ready", "Task failed"]


async def test_several_pages_read_as_one_view(monkeypatch: pytest.MonkeyPatch) -> None:
    """Overseer > Logs: every page's containers merged by time, each line
    naming the page it belongs to."""
    lines = {REDIS.name: [log_line(1, "cache up")], SYSTEM: [log_line(2, "task done")]}
    use_runtime(monkeypatch, FakeRuntime(REDIS, WORKER, lines=lines))
    view = await ui_logs.recent(["redis", "worker"], {})
    assert [(row["page"], row["message"]) for row in view["lines"]] == [
        ("worker", "task done"),
        ("redis", "cache up"),
    ]


async def test_the_sources_are_the_pages_with_a_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(REDIS, WORKER))
    assert ui_logs.sources(await ui_logs.containers()) == [
        {"page": "redis", "title": "Cache", "containers": []},
        {"page": "worker", "title": "Worker", "containers": []},
    ]


async def test_a_source_with_several_containers_lists_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    use_runtime(monkeypatch, FakeRuntime(WORKER, STOPPED))
    (worker,) = ui_logs.sources(await ui_logs.containers())
    assert worker["containers"] == [
        {"name": SYSTEM, "label": "system"},
        {"name": MEDIA, "label": "media"},
    ]


@pytest.mark.parametrize(
    ("raw", "prefix", "message"),
    [
        (
            "2026-10-04 02:13:18 [info ] Active LLM",
            "2026-10-04 02:13:18 [info ] ",
            "Active LLM",
        ),
        (
            "[2026-10-04 02:13:18,198][taskiq.worker][INFO ][MainProcess] Started",
            "[2026-10-04 02:13:18,198][taskiq.worker][INFO ][MainProcess] ",
            "Started",
        ),
        ("INFO:     127.0.0.1 - GET /health", "INFO:     ", "127.0.0.1 - GET /health"),
        ("[02:13:16] 1 change detected", "[02:13:16] ", "1 change detected"),
        (
            "2026-10-04 02:13:18.123 UTC [1] LOG:  checkpoint",
            "2026-10-04 02:13:18.123 UTC [1] ",
            "LOG:  checkpoint",
        ),
        ("2026-10-04 02:13:18 the end", "2026-10-04 02:13:18 ", "the end"),
        ("plain words", "", "plain words"),
        ("2026-10-04 02:13:18 ", "", "2026-10-04 02:13:18 "),  # nothing after it
    ],
)
async def test_the_lead_the_columns_repeat_is_split_off(
    cache_lines: Callable[..., Awaitable[Any]], raw: str, prefix: str, message: str
) -> None:
    """A plain line's leading time and level (which the time cell and the
    level tag already show) as ``prefix``: the UIs leave it out, and a copy
    keeps it."""
    (row,) = (await cache_lines(raw))["lines"]
    assert (row["prefix"], row["message"]) == (prefix, message)


async def test_each_service_keeps_one_color(
    cache_lines: Callable[..., Awaitable[Any]],
) -> None:
    """An index into the shared chart ramp, the same for a service on every
    page and in both UIs, and different for every service."""
    colors = {page: ui_logs.color_of(page) for page in runtime.PAGES}
    assert len(set(colors.values())) == len(colors)
    assert all(0 <= c < ui_logs.RAMP for c in colors.values())
    (row,) = (await cache_lines("up"))["lines"]
    assert row["color"] == colors["redis"]


async def test_a_line_names_its_container_only_where_its_service_has_several(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One source column: the worker's lines say which of its containers
    (what their names do not share), the cache's one container needs none."""
    lines = {
        SYSTEM: [log_line(1, "a")],
        MEDIA: [log_line(2, "b")],
        REDIS.name: [log_line(3, "c")],
    }
    use_runtime(monkeypatch, FakeRuntime(REDIS, WORKER, STOPPED, lines=lines))
    view = await ui_logs.recent(["worker", "redis"], {})
    assert {(row["message"], row["source"]) for row in view["lines"]} == {
        ("a", "system"),
        ("b", "media"),
        ("c", ""),
    }


async def test_the_volume_counts_the_windows_lines_by_level(
    cache_lines: Callable[..., Awaitable[Any]],
) -> None:
    """A bar per slice of the window, its lines stacked by tone, so where
    things went wrong shows before a line is read."""
    view = await cache_lines(
        _json("info", "up"),
        _json("error", "down"),
        _json("warning", "slow"),
        "plain",
        query=f"window={ui_logs.ALL}",
        volume=True,
    )
    volume = view["volume"]
    assert len(volume) == ui_logs.VOLUME_BARS
    totals = {tone: sum(bar[tone] for bar in volume) for tone in ui_logs.VOLUME_TONES}
    assert totals == {"error": 1, "warn": 1, "other": 2}
    assert all(bar["from"] < bar["to"] for bar in volume)


async def test_a_picked_container_narrows_its_page_to_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``container``: of a page with several, only the ones picked; a page
    with none picked shows every container."""
    lines = {
        SYSTEM: [log_line(1, "a")],
        MEDIA: [log_line(2, "b")],
        REDIS.name: [log_line(3, "c")],
    }
    use_runtime(monkeypatch, FakeRuntime(REDIS, WORKER, STOPPED, lines=lines))
    query = QueryParams({"container": SYSTEM})
    view = await ui_logs.recent(["worker", "redis"], query)
    assert sorted(row["message"] for row in view["lines"]) == ["a", "c"]
    # Read alone, it is still the worker's ``system``.
    assert {r["message"]: r["source"] for r in view["lines"]}["a"] == "system"


async def test_a_page_without_a_container_keeps_its_reason_among_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Read from a lookup that found other pages' containers, a page with
    none still says why, as it would looked up alone."""
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    found = await ui_logs.containers(["redis", "worker"])
    alone = await ui_logs.containers(["worker"])
    view = await ui_logs.recent(["worker"], {}, found=found)
    assert alone.note and view["note"] == alone.note


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("app_service=ai", {"ai one", "ai two"}),
        ("app_service=ai&app_service=auth", {"ai one", "ai two", "auth"}),
        ("app_service=ai&service=redis", {"ai one", "ai two", "infra"}),
        (f"app_service=auth&container={MEDIA}", {"auth", "ai two"}),
        ("app_component=worker", {"ai one"}),
    ],
)
async def test_application_services_filter_history_and_stream_across_containers(
    monkeypatch: pytest.MonkeyPatch, streaming: bool, query: str, expected: set[str]
) -> None:
    def record(second: int, event: str, owner: str, **more: str) -> LogLine:
        fields = {"level": "info", "event": event, "app_service": owner, **more}
        return log_line(second, json.dumps(fields))

    lines = {
        SYSTEM: [
            record(1, "ai one", "ai", app_component="worker"),
            record(2, "auth", "auth"),
        ],
        MEDIA: [record(3, "ai two", "ai")],
        REDIS.name: [log_line(4, "infra")],
    }
    use_runtime(
        monkeypatch, FakeRuntime(REDIS, WORKER, STOPPED, lines=lines, followed=lines)
    )
    filters = QueryParams(query + "&window=0")
    if streaming:
        rows = [
            row
            async for batch in ui_logs.follow(["worker", "redis"], filters)
            for row in batch
        ]
    else:
        view = await ui_logs.recent(["worker", "redis"], filters, volume=True)
        rows = view["lines"]
        assert sum(bar["total"] for bar in view["volume"]) == len(expected)
    assert {row["message"] for row in rows} == expected
    assert all(
        row["app_service"] == "ai" for row in rows if row["message"].startswith("ai")
    )
