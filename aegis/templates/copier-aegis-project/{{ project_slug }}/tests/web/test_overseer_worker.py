"""The Overseer Worker page: queues first (how full, whose backlog, how
well), then the Flet worker modal's task history and lifecycle."""

from collections.abc import Generator
import re
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import overseer_worker
from app.components.web_frontend.assets import STATIC_DIR
from app.services.system import ui_worker
from app.services.system.models import ComponentStatus
from app.services.system.ui import get_component_title
from tests._fake_runtime import queue_status as _queue
from tests._fake_runtime import worker_status
from tests.web.dom import none, one, select, text
from tests.web.overseer import page_html, sent_events, sign_in, status_with


def _worker(*queues: ComponentStatus) -> ComponentStatus:
    return worker_status(
        *queues,
        message="TaskIQ worker infrastructure: 2 queues",
        redis_url="redis://redis:6379",
    )


WORKER = _worker(
    _queue(
        "system",
        queued_jobs=30,
        jobs_ongoing=4,
        jobs_completed=90,
        jobs_failed=0,
        oldest_waiting_seconds=3720,
    ),
    _queue(
        "load_test",
        queued_jobs=10,
        jobs_completed=10,
        jobs_failed=10,
        failure_rate_percent=50.0,
    ),
)

TASKS = [
    {
        "job_id": "abc123",
        "name": "system_health_check",
        "queue": "system",
        "status": "failed",
        "enqueued_at": "2026-09-27T10:00:00+00:00",
        "started_at": "2026-09-27T10:00:01+00:00",
        "finished_at": "2026-09-27T10:00:03+00:00",
        "duration_ms": "2000",
        "description": "Check every component.",
        "error": "Redis timed out",
    }
]

LIFECYCLE = {
    "startup": [
        {
            "name": "on_startup",
            "role": {"label": "Hook", "tone": "accent"},
            "module": "app.worker",
            "details": {},
        }
    ],
    "jobs": [
        {
            "name": "system_health_check",
            "role": {"label": "Task", "tone": "muted"},
            "module": "app.tasks",
            "details": {"Description": "Check every component."},
        }
    ],
    "shutdown": [],
}


RUNTIME = [
    {
        "worker": "a1b2:96",
        "queue": "load_test",
        "engine": "taskiq",
        "version": "0.12.6",
        "processes": "1",
        "concurrency": "100",
        "configured": "50",
        "source": "WORKER_QUEUES[load_test]",
        "busy": "0",
    },
    {
        "worker": "c3d4:12",
        "queue": "system",
        "engine": "taskiq",
        "version": "0.12.6",
        "processes": "1",
        "concurrency": "10",
        "configured": "10",
        "source": "WORKER_QUEUE_DEFAULT",
        "busy": "4",
    },
]


@pytest.fixture
def seen() -> dict[str, Any]:
    return {}


@pytest.fixture
def signed_in(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, seen: dict[str, Any]
) -> Generator[TestClient]:
    sign_in(app, monkeypatch, status_with(WORKER))

    async def worker() -> ComponentStatus:
        return WORKER

    async def tasks(**kwargs: Any) -> tuple[list[dict[str, Any]], int]:
        seen.update(kwargs)
        return TASKS, 60

    def lifecycle(queue: str) -> dict[str, Any]:
        seen["lifecycle"] = queue
        return LIFECYCLE

    monkeypatch.setattr(ui_worker, "load_worker", worker)
    monkeypatch.setattr(overseer_worker, "load_tasks", tasks)
    monkeypatch.setattr(overseer_worker, "load_lifecycle", lifecycle)

    async def reports() -> list[dict[str, str]]:
        return RUNTIME

    monkeypatch.setattr(ui_worker, "load_runtime", reports)
    monkeypatch.setattr(overseer_worker, "misnamed_queues", lambda: [])
    with TestClient(app) as client:
        yield client


def _get(client: TestClient, section: str = "", query: str = "") -> str:
    return page_html(client, "/overseer/components/worker", section, query)


class TestSections:
    def test_overview_then_tasks_runtime_and_lifecycle(
        self, signed_in: TestClient
    ) -> None:
        html = _get(signed_in)
        subnav = one(html, "#overseer-subnav")
        assert text(one(subnav, "h2")) == get_component_title("worker")
        assert [text(a) for a in select(subnav, "nav a")] == [
            "Overview",
            "Tasks",
            "Load tests",
            "Runtime",
            "Lifecycle",
            "Container",
            "Logs",
            "Settings",
        ]

        # Stacked, they pushed the page below the first screen.
        nav = one(one(html, "#overseer-subnav"), "nav")
        assert {"flex", "overflow-x-auto", "md:block"} <= set(nav.get("class").split())
        assert all("hidden" in h.get("class").split() for h in select(nav, "h3"))


class TestOverview:
    def test_the_totals_lead_and_the_queues_stream_themselves(
        self, signed_in: TestClient
    ) -> None:
        html = _get(signed_in)
        strip = text(one(html, "#worker-figures"))
        # The reported 100 + 10 held, not the configured 10 + 10.
        assert "4 / 110" in strip and "4% of capacity" in strip
        assert "slots" not in strip
        assert "40" in strip  # waiting
        assert "90.9%" in strip  # 100 of 110 finished succeeded

        # The page header renders once; the numbers live in the stream.
        page = next(h for h in select(html, "header") if select(h, "h1"))
        header = text(page)
        assert "Overview" in header and "completed" not in header

        card = one(html, "#worker-distribution")
        waiting = select(card, '[data-bar="backlog"] [data-share]')
        finished = select(card, '[data-bar="work"] [data-share]')
        # In the cards' order: the failing load_test queue first.
        assert [s.get("data-share") for s in waiting] == ["25", "75"]
        assert [s.get("data-share") for s in finished] == ["18", "82"]

        live = one(html, "#worker-live")
        assert live.get("sse-connect") == overseer_worker.QUEUES_EVENTS
        assert one(live, "[sse-swap]").get("sse-swap") == overseer_worker.QUEUES_EVENT
        assert live.get("hx-trigger") is None

    def test_a_card_per_queue_the_failing_one_first_and_marked(
        self, signed_in: TestClient
    ) -> None:
        html = _get(signed_in)
        # A queue that is failing is the one to look at, so it leads whatever order
        # the queues were declared in.
        cards = select(html, "#worker-queues [data-queue]")
        assert [c.get("data-queue") for c in cards] == ["load_test", "system"]

        failing = one(html, '#worker-queues [data-queue="load_test"]')
        fine = one(html, '#worker-queues [data-queue="system"]')
        assert failing.get("data-tone") == "error"
        assert "tone-border" in failing.get("class", "")
        assert fine.get("data-tone") != "error"

        # Each card is a fold, open to start, named so the page keeps what was folded
        # when the queues re-send themselves.
        card = one(html, '#worker-queues [data-queue="system"]')
        assert card.tag == "details"
        assert card.get("open") is not None
        assert card.get("data-fold") == "worker-queue:system"
        assert "system" in text(one(card, "summary"))

        assert "50.0%" in text(one(failing, "[data-outcome]"))
        state = one(failing, "[data-state]")
        assert state.get("data-tone") == "error"  # Failing
        assert "50.0% failing" in text(state)  # the badge names its reason

    def test_a_queue_shows_how_full_it_is_and_what_waits(
        self, signed_in: TestClient
    ) -> None:
        html = _get(signed_in)
        card = one(html, '#worker-queues [data-queue="system"]')
        slots = select(card, ".worker-slot")
        assert len(slots) == 10
        assert len(select(card, '.worker-slot[data-busy="true"]')) == 4
        assert "4 of 10 slots taken" in text(card)
        # A slot is a started job, not a running core: said where it shows.
        assert "one at a time per process" in one(
            card, ".worker-stage__note[title]"
        ).get("title")

        waiting = one(card, "[data-waiting]")
        assert "30" in text(waiting)
        assert len(select(waiting, ".worker-pile [data-lit]")) == 30
        assert "1 block" not in text(waiting)

        # A small count can hide a job stuck for an hour; its age cannot.
        system = text(one(html, '[data-queue="system"] [data-waiting]'))
        assert "oldest 1h 2m" in system
        load = text(one(html, '[data-queue="load_test"] [data-waiting]'))
        assert "oldest" not in load

        assert "jobs/s" not in text(one(html, '[data-queue="system"] [data-outcome]'))

        # No history yet on a fresh page: the stream fills it in.
        trend = one(html, '[data-queue="system"] [data-trend]')
        assert "measuring" in text(trend)

    def test_a_big_backlog_says_what_a_block_holds(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def busy() -> ComponentStatus:
            return _worker(_queue("system", queued_jobs=342))

        monkeypatch.setattr(ui_worker, "load_worker", busy)
        waiting = one(_get(signed_in), '[data-queue="system"] [data-waiting]')
        assert len(select(waiting, ".worker-pile [data-lit]")) == 38
        assert "1 block ≈ 9 jobs" in text(waiting)

    def test_a_broken_worker_says_why(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Queues that fail to import are an outage, shown as one."""
        from app.services.system.models import ComponentStatusType

        async def broken() -> ComponentStatus:
            return ComponentStatus(
                name="worker",
                status=ComponentStatusType.UNHEALTHY,
                message="Worker queues failed to import: system: No module named 'taskiq_redis'",
            )

        monkeypatch.setattr(ui_worker, "load_worker", broken)
        problem = text(one(_get(signed_in), "#worker-queues [data-problem]"))
        assert "taskiq_redis" in problem

    def test_no_queues_says_so(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def idle() -> ComponentStatus:
            return ComponentStatus(name="worker", message="No active workers")

        monkeypatch.setattr(ui_worker, "load_worker", idle)
        html = _get(signed_in)
        one(html, "#worker-queues [data-empty]")
        none(html, "#worker-queues [data-queue]")


class TestTrends:
    """Rate, drain and a line, from the queues sampler's kept series: the
    same for every viewer, and kept across a reconnect."""

    def test_kept_series_become_a_rate_a_drain_and_a_line(self) -> None:
        view = {"queues": [{"name": "q", "queued": 252, "completed": 148, "failed": 0}]}
        found = {
            "q:queued": [(0.0, 300.0), (10.0, 276.0), (20.0, 252.0)],
            "q:done": [(0.0, 100.0), (10.0, 124.0), (20.0, 148.0)],
        }
        q = overseer_worker.add_trends(view, found)["queues"][0]
        assert q["rate"] == 2.4
        assert q["drain"] == "drains in ~2 min"
        assert len(q["spark"].split()) == 3

    @pytest.mark.asyncio
    async def test_every_view_reads_one_health_check(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checks = []

        async def worker() -> ComponentStatus:
            checks.append(1)
            return WORKER

        async def no_reports() -> list[Any]:
            return []

        monkeypatch.setattr(ui_worker, "load_worker", worker)
        monkeypatch.setattr(ui_worker, "load_runtime", no_reports)
        first = await overseer_worker.queues_view()
        second = await overseer_worker.queues_view()
        assert first["queues"] == second["queues"] and len(checks) == 1


class TestQueuesStream:
    @pytest.mark.asyncio
    async def test_sends_the_queues_only_when_they_change(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def worker() -> ComponentStatus:
            return WORKER

        async def no_reports() -> list[Any]:
            return []  # the workers' own reports live in Redis; none here

        monkeypatch.setattr(ui_worker, "load_worker", worker)
        monkeypatch.setattr(ui_worker, "load_runtime", no_reports)
        monkeypatch.setattr(overseer_worker, "QUEUES_INTERVAL_SECONDS", 0)
        events = await sent_events(overseer_worker.queues_events(max_frames=3))
        assert len(events) == 1
        assert events[0].startswith(f"event: {overseer_worker.QUEUES_EVENT}\n")


class TestTasks:
    def test_rows_and_failed_detail(self, signed_in: TestClient) -> None:
        html = _get(signed_in, "tasks")
        row = select(html, "tbody tr:not([data-detail])")[0]
        assert "system_health_check" in text(row) and "2.0s" in text(row)
        assert one(row, "[data-tone]").get("data-tone") == "error"
        detail = text(one(html, "tr[data-detail]"))
        assert "Redis timed out" in detail and "abc123" in detail

        # The task is a run of its own id (``run_log``): the row loads the run's log
        # once opened.
        loader = one(html, "tr[data-detail] [data-run-log-of='abc123']")
        assert loader.get("hx-get") == "/partials/overseer/runs/abc123/log"
        assert loader.get("hx-trigger") == "intersect once"

    def test_filters_by_queue_and_status(
        self, signed_in: TestClient, seen: dict[str, Any]
    ) -> None:
        html = _get(signed_in, "tasks", "queue=system&status=failed")
        assert seen["queue"] == "system" and seen["status"] == "failed"
        current = [
            text(a)
            for a in select(html, 'a[aria-current="page"]')
            if a.get("href", "").find("tasks") >= 0
        ]
        assert "system" in current and "Failed" in current

    def test_every_queue_by_default(
        self, signed_in: TestClient, seen: dict[str, Any]
    ) -> None:
        _get(signed_in, "tasks")
        assert seen["queue"] is None and seen["status"] is None

    def test_pages(self, signed_in: TestClient, seen: dict[str, Any]) -> None:
        html = _get(signed_in, "tasks", "page=2&queue=system")
        assert seen["offset"] == overseer_worker.PAGE_SIZE
        nxt = one(html, 'nav[aria-label="Pagination"] a[rel="next"]')
        assert "queue=system" in nxt.get("href")


class TestRuntime:
    """What each worker process is really running with, as it reported."""

    def test_a_card_per_process_flagged_when_off_its_setting(
        self, signed_in: TestClient
    ) -> None:
        html = _get(signed_in, "runtime")
        cards = select(html, "[data-runtime]")
        assert [c.get("data-runtime") for c in cards] == ["a1b2:96", "c3d4:12"]
        facts = text(cards[0])
        assert "taskiq 0.12.6" in facts and "load_test" in facts

        # Running 100 when the settings ask 50: started outside the entrypoint.
        load, system = cards
        warning = text(one(load, "[data-mismatch]"))
        assert "100" in warning and "WORKER_QUEUES[load_test]" in warning
        none(system, "[data-mismatch]")
        assert "10 per process" in text(system)
        assert "WORKER_QUEUE_DEFAULT" in text(system)

    def test_settings_naming_a_missing_queue_are_flagged(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(overseer_worker, "misnamed_queues", lambda: ["sytem"])
        banner = text(one(_get(signed_in, "runtime"), "[data-misnamed]"))
        assert "sytem" in banner

    def test_no_reports_says_how_to_get_one(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def nothing() -> list[dict[str, str]]:
            return []

        monkeypatch.setattr(ui_worker, "load_runtime", nothing)
        one(_get(signed_in, "runtime"), "[data-empty]")


class TestReportedCapacity:
    def test_each_process_shows_its_own_running_jobs(
        self, signed_in: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Two processes on a queue are two rows of slots, each lit by the
        jobs that process is running, whatever the backend."""
        two = [
            {"worker": worker, "queue": "load_test", "concurrency": "3", "busy": busy}
            for worker, busy in (("a1b2:96", "2"), ("a1b2:97", "1"))
        ]

        async def reports() -> list[dict[str, str]]:
            return two

        monkeypatch.setattr(ui_worker, "load_runtime", reports)
        card = one(_get(signed_in), '#worker-queues [data-queue="load_test"]')
        rows = select(card, "[data-process]")

        assert [r.get("data-process") for r in rows] == ["a1b2:96", "a1b2:97"]
        assert [len(select(r, ".worker-slot")) for r in rows] == [3, 3]
        lit = [len(select(r, '.worker-slot[data-busy="true"]')) for r in rows]
        assert lit == [2, 1]

    def test_the_overview_counts_what_the_workers_really_hold(
        self, signed_in: TestClient
    ) -> None:
        """Reported limits beat the configured one: 100 held is 100."""
        card = one(_get(signed_in), '#worker-queues [data-queue="load_test"]')
        assert "of 100 slots taken" in text(card)


class TestLifecycle:
    def test_steps_for_the_picked_queue(
        self, signed_in: TestClient, seen: dict[str, Any]
    ) -> None:
        html = _get(signed_in, "lifecycle", "queue=load_test")
        assert seen["lifecycle"] == "load_test"
        jobs = one(html, "#lifecycle-jobs")
        assert "system_health_check" in text(jobs) and "Task" in text(jobs)
        one(html, "#lifecycle-startup")

    def test_the_first_queue_by_default(
        self, signed_in: TestClient, seen: dict[str, Any]
    ) -> None:
        """The first as the overview orders them: the failing one."""
        _get(signed_in, "lifecycle")
        assert seen["lifecycle"] == "load_test"


def test_the_queue_card_stays_compact_when_it_stacks() -> None:
    """Below ``lg`` the stages stack: Waiting across the card, Running and
    Done side by side under it, and the cells keep a small size rather
    than stretch to the card's width."""
    css = (STATIC_DIR / "input.css").read_text()
    for rule in (
        r"\.worker-flow > \[data-waiting\] \{ @apply sm:col-span-2 lg:col-span-1;",
        r"\.worker-flow \{ @apply grid gap-4 sm:grid-cols-2 lg:grid-cols-",
        r"\.worker-pile \{ @apply grid grid-cols-\[repeat\(20,minmax\(0,[\d.]+rem\)\)\]",
        r"\.worker-slots \{ @apply grid grid-cols-\[repeat\(10,minmax\(0,[\d.]+rem\)\)\]",
    ):
        assert re.search(rule, css), rule
