"""The system's status, read from this host with a check of one's own in it."""

import pytest

from app.services.system import (
    ComponentStatus,
    get_system_status,
    health,
    is_system_healthy,
    register_health_check,
)
from app.services.system.models import ComponentStatusType


async def test_a_check_counts_as_soon_as_it_is_registered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Under Aegis's components, whatever status was kept before it."""
    for kept in ("_health_checks", "_service_health_checks"):
        monkeypatch.setattr(health, kept, {})  # and put back after
    monkeypatch.setattr(health, "_status_cache", None)
    before = await get_system_status()

    async def well() -> ComponentStatus:
        return ComponentStatus(name="well", message="It is")

    async def down() -> ComponentStatus:
        return ComponentStatus(
            name="down", message="It is", status=ComponentStatusType.UNHEALTHY
        )

    register_health_check("well", well)
    register_health_check("down", down)

    checks = "aegis.components"
    assert f"{checks}.well" not in before.healthy_components
    status = await get_system_status()
    assert f"{checks}.well" in status.healthy_components
    assert f"{checks}.down" in status.unhealthy_components
    assert await is_system_healthy() is False
