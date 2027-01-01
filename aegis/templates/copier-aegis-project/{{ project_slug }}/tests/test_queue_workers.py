"""Per-queue worker settings: validated on load, one default for the rest."""

import json
from typing import Any

from pydantic import ValidationError
import pytest

from app.components.worker import queue_discovery
from app.core.config import Settings, settings
from app.core.queue_workers import QueueWorker, concurrency_for


@pytest.fixture
def queues(monkeypatch: pytest.MonkeyPatch) -> None:
    """``system`` has settings of its own; every other queue the default."""
    own = QueueWorker(concurrency=4, timeout_seconds=42)
    monkeypatch.setattr(settings, "WORKER_QUEUES", {"system": own})
    monkeypatch.setattr(settings, "WORKER_QUEUE_DEFAULT", QueueWorker(concurrency=9))


@pytest.mark.parametrize(
    "fields",
    [
        {"concurency": 5},
        {"concurrency": 0},
        {"concurrency": -1},
        {"max_wait_seconds": 0},
        {"timeout_seconds": 0},
    ],
    ids=str,
)
def test_a_bad_value_in_the_environment_stops_the_settings(
    fields: dict[str, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WORKER_QUEUES", json.dumps({"system": fields}))
    with pytest.raises(ValidationError, match=next(iter(fields))):
        Settings()


def test_the_settings_read_the_queues_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WORKER_QUEUES", '{"load_test": {"concurrency": 100}}')
    assert Settings().WORKER_QUEUES == {"load_test": QueueWorker(concurrency=100)}


@pytest.mark.usefixtures("queues")
def test_a_queue_runs_on_its_own_settings_or_the_default() -> None:
    assert concurrency_for("system") == 4
    assert concurrency_for("media") == 9


@pytest.mark.usefixtures("queues")
@pytest.mark.parametrize(
    ("named", "shown"),
    [({}, (4, 42)), ({"max_jobs": 7}, (7, 42)), ({"timeout": 9}, (4, 9))],
    ids=["the queue's", "its own jobs", "its own timeout"],
)
def test_the_dashboards_read_the_configured_limits(
    named: dict[str, Any], shown: tuple[int, int]
) -> None:
    """What the health check and Overseer show, not a constant."""
    metadata = queue_discovery.build_metadata("system", [], **named)
    assert (metadata["max_jobs"], metadata["timeout"]) == shown
