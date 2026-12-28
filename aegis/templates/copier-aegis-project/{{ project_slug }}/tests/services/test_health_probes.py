"""The host checks (``health_probes``): CPU is psutil's share since its
previous read in this process, so two reads moments apart would make the
second one read idle. The cached readings are taken once however many ask
at once (the health walk and Overseer's host sampler, say)."""

import asyncio
from unittest.mock import MagicMock

import pytest

from app.services.system import health_probes
from app.services.system.models import ComponentStatus, ComponentStatusType


async def test_readers_at_once_share_one_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[float] = []

    def cpu_percent(_: object) -> float:
        reads.append(62.5)
        return 62.5

    monkeypatch.setattr(health_probes.psutil, "cpu_percent", cpu_percent)
    health_probes._system_metrics_cache.clear()
    first, again = await asyncio.gather(
        health_probes.host_metrics(), health_probes.host_metrics()
    )
    assert len(reads) == 1
    assert first["cpu"].metadata["percent_used"] == 62.5
    assert again["cpu"].metadata["percent_used"] == 62.5


@pytest.mark.parametrize(
    ("name", "told"),
    [
        ("cache", [("startup", "success"), ("status_change", "error")]),
        ("cpu", []),  # the host's figures come and go: no news
    ],
)
async def test_activity_tells_a_parts_first_status_and_each_change_of_it(
    monkeypatch: pytest.MonkeyPatch, name: str, told: list[tuple[str, str]]
) -> None:
    activity = MagicMock()
    monkeypatch.setattr(health_probes, "activity", activity)
    monkeypatch.setattr(health_probes, "_previous_status", {})
    well, ill = ComponentStatusType.HEALTHY, ComponentStatusType.UNHEALTHY

    for status in (well, well, ill, ill):

        async def check(status: ComponentStatusType = status) -> ComponentStatus:
            return ComponentStatus(name=name, status=status, message="")

        await health_probes._run_health_check(name, check)

    events = [call.kwargs for call in activity.add_event.call_args_list]
    assert [(e["event_type"], e["status"]) for e in events] == told
