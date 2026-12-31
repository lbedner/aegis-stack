"""What is true of a part now (``node_now``): its health, its errors, its
containers and its spend, read when asked; and what is wrong across the
app, the one line an assistant's message carries while something is."""

from datetime import UTC, datetime
from typing import Any

import pytest

from app.core.ontology.model import Kind, PartNode, QueueNode
from app.core.parts import Category
from app.core.tools import result_data
from app.services.system import live_status, node_now, tools, ui_errors, ui_runtime
from app.services.system.models import ComponentStatus, SystemStatus
from tests._error_store import issue_of, occurrence
from tests._health import STUCK, group, status_of, use_status

ISSUE = issue_of(occurrence("abc:1"))
BACKEND = PartNode(kind=Kind.COMPONENT, name="backend", category=Category.COMPUTE)


async def test_what_is_wrong_right_now_is_one_line(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The line her current message carries while something is wrong
    (2026-10-16): the system prompt keeps nothing live, so its cache
    holds."""
    use_status(monkeypatch, STUCK)

    now = await node_now.right_now()

    assert [a.name for a in now.attention] == ["aegis.components.worker"]
    line = now.line()
    assert line is not None and "worker" in line and "1 queue stuck" in line


async def test_health_it_could_not_read_is_not_all_clear(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Silence would read as all clear: a process that sees only part of
    the checks says so, and a read that fails says so and by what, never
    failing the turn it rides (2026-10-16)."""

    async def broken() -> tuple[SystemStatus, str | None]:
        raise RuntimeError("checks down")

    use_status(monkeypatch, status_of(), live_status.PARTIAL)
    assert live_status.PARTIAL in ((await node_now.right_now()).line() or "")

    monkeypatch.setattr(live_status, "live_status", broken)
    line = (await node_now.right_now()).line() or ""
    assert "could not be read" in line and "RuntimeError" in line


def test_nothing_wrong_says_nothing() -> None:
    assert node_now.RightNow(attention=(), read_at=datetime.now(UTC)).line() is None


async def test_an_ai_that_keeps_no_ledger_reads_no_spend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An AI service without a database keeps no ledger, so its facade
    offers no spend: the AI node reads none rather than raising."""
    ai = pytest.importorskip("app.services.ai.service")

    def offered(name: str) -> Any:
        raise AttributeError(name)

    monkeypatch.setattr(ai, "__all__", [n for n in ai.__all__ if n != "spend_windows"])
    monkeypatch.setattr(ai, "__getattr__", offered)
    node = PartNode(kind=Kind.SERVICE, name="ai", category=Category.APP)
    assert await node_now._spend(node) == ()


@pytest.fixture
def sampled(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """One container on any page, as the sampler last read it; the pages
    asked for."""
    asked: list[str] = []
    row = {
        "name": "worker-system-1",
        "state": "running",
        "restarts_value": 0,
        "uptime_seconds": 3600,
        "cpu_value": 1.5,
        "memory_value": 200 * 1024**2,
        "memory_capacity": 1024**3,
        "memory_percent": 19.5,
    }

    async def read(page: str) -> dict[str, Any]:
        asked.append(page)
        return {"rows": [row], "note": None}

    monkeypatch.setattr(ui_runtime, "sampled", read)
    return asked


async def test_a_part_says_what_is_true_of_it_now(
    monkeypatch: pytest.MonkeyPatch, sampled: list[str]
) -> None:
    """Its health check, the errors it owns and each container behind it,
    read when asked, as one model: live data she reads off the node, not
    out of her prompt (2026-10-16). Asked which worker was using the
    memory, she had only the warning's one line (2026-10-24)."""
    asked: list[dict[str, str]] = []

    async def load(query: dict[str, str], part: Any = None) -> dict[str, Any]:
        asked.append(query)
        return ui_errors.DEFAULTS | {"error_rows": [ISSUE], "error_total": 1}

    monkeypatch.setattr(ui_errors, "load", load)
    use_status(monkeypatch, STUCK)

    now = await node_now.now_of(BACKEND)

    assert now is not None
    assert now.health is not None and now.health.name == "backend"
    assert asked == [{"app_component": "backend"}]
    assert (now.errors, now.errors_total) == ((ISSUE,), 1)
    assert sampled == [ui_runtime.page_of("backend")]
    (box,) = now.containers
    assert (box.name, box.state, box.restarts) == ("worker-system-1", "running", 0)
    assert (box.memory_mb, box.memory_limit_mb, box.memory_percent) == (200, 1024, 19.5)
    assert box.cpu_percent == 1.5


async def test_health_of_a_part_says_what_its_containers_use(
    monkeypatch: pytest.MonkeyPatch, sampled: list[str]
) -> None:
    """Asked what is happening on a worker, she reaches for health: it
    carries the same containers as the part's ontology answer."""
    use_status(monkeypatch, STUCK)

    result = result_data(await tools.health(component="component:worker"))

    assert sampled == [ui_runtime.page_of("worker")]
    (box,) = [node_now.ContainerNow.model_validate(c) for c in result["containers"]]
    assert (box.memory_mb, box.memory_limit_mb) == (200, 1024)


@pytest.mark.queryspy(allow_n_plus_one=True)  # calls in turn, one read each
async def test_a_queue_has_its_own_health_and_a_part_named_like_it_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The load test queue's check sits under the worker's queues; read by
    name anywhere in the tree it was the load test service's (2026-10-25),
    from the node and from the health tool alike."""
    queue = QueueNode(name="load_test", owner="component:backend")
    shared = PartNode(kind=Kind.SHARED, name="load_test", category=Category.STACK)
    of_queue = ComponentStatus(name="load_test", message="idle")
    of_service = ComponentStatus(name="load_test", message="a service's")
    # The service's is met first, by a search of the whole tree.
    services = group("services", of_service)
    queues = group("components", group("worker", group("queues", of_queue)))
    use_status(monkeypatch, status_of(group("aegis", services, queues)))

    for node, check in ((queue, of_queue), (shared, of_service)):
        now = await node_now.now_of(node)
        assert now is not None and now.health == check
    told = result_data(await tools.health(queue.id))
    assert told["component"]["message"] == "idle"
