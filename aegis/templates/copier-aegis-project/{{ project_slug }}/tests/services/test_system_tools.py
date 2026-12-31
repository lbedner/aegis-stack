"""Overseer's reads as tools: what is wrong now (``health``), what broke
(``errors``) and what led up to it (``logs``), for an agent or an MCP
client."""

from collections.abc import Callable, Mapping, Sequence
import json
from typing import Any

import httpx
import pytest

from app.core.tools import get_tool, result_data
from app.services.system import health, live_status, tools, ui_errors, ui_logs
from app.services.system.models import ComponentStatus, SystemStatus
from tests._error_store import issue_of, occurrence
from tests._health import STUCK, status_of, use_status

# What the registry holds in the webserver, and in any other process.
HERE = {"components": ("worker",), "services": ()}
NONE: dict[str, tuple[str, ...]] = {"components": (), "services": ()}


@pytest.fixture
def stuck(monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker is unhealthy, the backend is not."""
    use_status(monkeypatch, STUCK)


@pytest.mark.parametrize(
    ("name", "admin"),
    [
        # An operator's: refused to anyone else before it runs, and hidden
        # from a non-admin MCP token.
        ("health", True),
        ("errors", True),
        ("logs", True),
        ("aggregate", True),
        ("ontology", False),  # it tells each reader only what is theirs
    ],
)
def test_each_is_a_read_and_says_whose(name: str, admin: bool) -> None:
    tool = get_tool(name)

    assert tool is not None
    assert (tool.effect, tool.admin) == ("read", admin)
    assert tool.description  # Overseer > MCP's one-liner


@pytest.mark.usefixtures("stuck")
async def test_health_is_a_tree_of_statuses_without_details() -> None:
    result = result_data(await tools.health())

    worker = result["components"]["aegis"]["parts"]["components"]["parts"]["worker"]
    assert worker == {"status": "unhealthy", "message": "1 queue stuck"}
    assert result["healthy"] is False
    assert "queues" not in json.dumps(result)


@pytest.mark.usefixtures("stuck")
async def test_health_counts_each_check_once_and_names_each_issue() -> None:
    """A part passing on its parts' issues (``aegis``, ``components``) is
    not one more: the counts are the checks', and every check that is not
    healthy is named, with its message."""
    result = result_data(await tools.health())

    assert result["counts"] == {"healthy": 1, "unhealthy": 1}
    assert result["attention"] == [
        {
            "name": "aegis.components.worker",
            "status": "unhealthy",
            "message": "1 queue stuck",
        }
    ]


@pytest.mark.usefixtures("stuck")
async def test_health_of_one_component_carries_its_details() -> None:
    result = result_data(await tools.health("worker"))

    assert result["component"]["metadata"]["queues"]["system"]["queued"] == 40


async def test_health_keeps_what_fits_a_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The dashboard's details are for a page: every table's schema is tens
    of thousands of tokens. An agent gets the rest, and the names of what
    was left out; a URL's password is hidden in every check already."""
    database = ComponentStatus(
        name="database",
        message="ok",
        metadata={
            "implementation": "postgresql",
            "url": "postgresql://app:secret@db:5432/app",
            "table_count": 50,
            "table_schemas": [
                {"name": f"t{i}", "columns": list("abcdefgh")} for i in range(50)
            ],
        },
    )
    use_status(monkeypatch, status_of(database))

    told = result_data(await tools.health("database"))["component"]["metadata"]
    assert told["implementation"] == "postgresql" and told["table_count"] == 50
    assert "secret" not in json.dumps(told)
    assert told["url"] == "postgresql://app:***@db:5432/app"
    assert told["omitted"] == ["table_schemas"]


async def test_a_few_short_rows_fit_where_a_schema_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The scheduler's jobs, each with when it runs next, are what she is
    asked for (2026-10-24: "when they run next" was left out)."""
    jobs = [
        {
            "job_id": f"job_{i}",
            "name": f"Job number {i}",
            "next_run": "2026-10-24T19:00:00",
            "schedule": "Every 1h",
            "function": "app.components.scheduler.main:scheduled_run",
            "description": "One run of a scheduled job: its task enqueued",
        }
        for i in range(6)
    ]
    scheduler = ComponentStatus(
        name="scheduler", message="ok", metadata={"upcoming_tasks": jobs}
    )
    use_status(monkeypatch, status_of(scheduler))

    told = result_data(await tools.health("scheduler"))["component"]["metadata"]
    assert [job["next_run"] for job in told["upcoming_tasks"]] == [
        "2026-10-24T19:00:00"
    ] * 6


@pytest.mark.usefixtures("stuck")
async def test_health_of_a_part_takes_its_ontology_id() -> None:
    """She holds the ontology's ids (``component:worker``): the check is
    the same part's."""
    result = result_data(await tools.health(component="component:worker"))
    assert result["component"]["name"] == "worker"


@pytest.mark.usefixtures("stuck")
async def test_health_of_an_unknown_component_names_the_known_ones() -> None:
    with pytest.raises(ValueError, match="worker"):
        await tools.health("nope")


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """What the webserver answers a health read made in this process, whose
    own walk finds ``STUCK``; the URLs asked."""

    def answer(
        response: httpx.Response | Exception, registered: dict[str, tuple[str, ...]]
    ) -> list[str]:
        asked: list[str] = []

        async def get(self: httpx.AsyncClient, url: str) -> httpx.Response:
            asked.append(url)
            if isinstance(response, Exception):
                raise response
            response.request = httpx.Request("GET", url)
            return response

        async def walk(force_refresh: bool = False) -> SystemStatus:
            return STUCK

        monkeypatch.setattr(health, "registered_health_names", lambda: registered)
        monkeypatch.setattr(health, "get_system_status", walk)
        monkeypatch.setattr(httpx.AsyncClient, "get", get)
        return asked

    return answer


async def test_live_status_walks_here_where_the_checks_are_registered(
    answers: Callable[..., list[str]],
) -> None:
    asked = answers(httpx.ConnectError("refused"), HERE)

    assert await live_status.live_status() == (STUCK, None)
    assert asked == []


async def test_live_status_asks_the_webserver_from_any_other_process(
    answers: Callable[..., list[str]],
) -> None:
    theirs = status_of(ComponentStatus(name="aegis", message="the webserver's"))
    body = {
        "healthy": True,
        "status": "healthy",
        "service": "demo",
        "version": "1",
        "components": theirs.model_dump(mode="json")["components"],
        "system_info": {},
        "timestamp": theirs.timestamp.isoformat(),
        "healthy_components": ["aegis"],
        "unhealthy_components": [],
        "health_percentage": 100.0,
    }
    asked = answers(httpx.Response(200, json=body), NONE)

    status, note = await live_status.live_status()

    assert (status.components["aegis"].message, note) == ("the webserver's", None)
    assert [url.endswith("/health/detailed") for url in asked] == [True]


@pytest.mark.parametrize(
    "response",
    [httpx.ConnectError("refused"), httpx.Response(200, json={"ok": True})],
    ids=["it is down", "something else, or an older build, on the port"],
)
async def test_live_status_says_when_it_only_sees_this_process(
    answers: Callable[..., list[str]], response: httpx.Response | Exception
) -> None:
    answers(response, NONE)

    assert await live_status.live_status() == (STUCK, live_status.PARTIAL)


@pytest.fixture
def errors_asked(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, Any]]:
    """One issue for any query; each query the store was asked, and the read
    it was asked with."""
    asked: list[tuple[Any, Any]] = []

    async def load(query: Mapping[str, str], part: Any = None) -> dict[str, Any]:
        asked.append((dict(query), part))
        issues = [issue_of(occurrence("abc:1"))]
        return ui_errors.DEFAULTS | {"error_rows": issues, "error_total": 1}

    monkeypatch.setattr(ui_errors, "load", load)
    return asked


async def test_errors_passes_its_filters_as_the_errors_page_query(
    errors_asked: list[tuple[Any, Any]],
) -> None:
    result = result_data(
        await tools.errors(
            text="boom", service="worker", level="error", window_seconds=3600
        )
    )

    ((query, _),) = errors_asked
    assert query == {
        "q": "boom",
        "service": "worker",
        "level": "error",
        "window": "3600",
    }
    assert result["total"] == 1
    assert result["issues"][0]["exception_type"] == "ValueError"


async def test_errors_of_one_issue_reads_its_detail(
    errors_asked: list[tuple[Any, Any]],
) -> None:
    await tools.errors(issue="abc")

    assert errors_asked == [({"issue": "abc"}, ui_errors.load_detail)]


async def test_errors_says_why_it_has_none(monkeypatch: pytest.MonkeyPatch) -> None:
    async def load(query: Mapping[str, str], part: Any = None) -> dict[str, Any]:
        return ui_errors.empty("disabled", "Error tracking needs the Redis component.")

    monkeypatch.setattr(ui_errors, "load", load)

    result = result_data(await tools.errors())

    assert result["note"] == "Error tracking needs the Redis component."


def _line(level: str, message: str) -> dict[str, Any]:
    return {
        "at": "10:00:00",
        "page": "worker",
        "instance": "my-app-worker-1",
        "level": level,
        "message": message,
        "logger": None,
        "fields": [],
        "trace": None,
        "color": 3,
        "copy_text": message,
    }


@pytest.fixture
def recent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], Any]]:
    calls: list[tuple[list[str], Any]] = []

    async def fake(pages: Sequence[str], query: Any, **kwargs: Any) -> dict[str, Any]:
        calls.append((list(pages), query))
        lines = [_line("error", f"line {i}") for i in range(5)]
        return {"lines": lines, "volume": [], "note": None}

    monkeypatch.setattr(ui_logs, "recent", fake)
    return calls


async def test_logs_reads_one_service_from_a_level_up(
    recent: list[tuple[list[str], Any]],
) -> None:
    await tools.logs(service="worker", level="error", text="boom", window_seconds=3600)

    pages, query = recent[0]
    assert pages == ["worker"]
    assert query.getlist("level") == ["error", "critical"]
    assert query.get("q") == "boom"
    assert query.get("window") == "3600"


async def test_logs_reads_every_service_by_default(
    recent: list[tuple[list[str], Any]],
) -> None:
    await tools.logs()

    pages, query = recent[0]
    assert set(pages) == set(tools.runtime.PAGES)
    assert query.getlist("level") == []


async def test_logs_keeps_what_a_reader_needs_up_to_the_limit(
    recent: list[tuple[list[str], Any]],
) -> None:
    result = result_data(await tools.logs(limit=2))

    assert len(result["lines"]) == 2
    assert set(result["lines"][0]) == {
        "at",
        "service",
        "container",
        "level",
        "message",
        "logger",
        "fields",
        "trace",
    }


async def test_logs_of_an_unknown_service_names_the_known_ones(
    recent: list[tuple[list[str], Any]],
) -> None:
    with pytest.raises(ValueError, match="worker"):
        await tools.logs(service="nope")
