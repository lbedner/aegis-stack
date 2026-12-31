"""The app's health as its reads find it (``live_status``), for a test."""

from datetime import UTC, datetime

import pytest

from app.services.system import live_status
from app.services.system.models import (
    ComponentStatus,
    ComponentStatusType,
    SystemStatus,
)


def group(name: str, *parts: ComponentStatus) -> ComponentStatus:
    """A check that passes on its parts' issues, and has none of its own."""
    wrong = [p for p in parts if not p.healthy]
    status = ComponentStatusType.UNHEALTHY if wrong else ComponentStatusType.HEALTHY
    return ComponentStatus(
        name=name,
        status=status,
        message=f"{len(wrong)} unhealthy" if wrong else "ok",
        sub_components={p.name: p for p in parts},
    )


def status_of(*components: ComponentStatus) -> SystemStatus:
    return SystemStatus(
        components={c.name: c for c in components},
        overall_healthy=all(c.healthy for c in components),
        timestamp=datetime.now(UTC),
    )


# The worker is stuck, and the backend is well.
STUCK = status_of(
    group(
        "aegis",
        group(
            "components",
            ComponentStatus(name="backend", message="ok", metadata={"routes": 12}),
            ComponentStatus(
                name="worker",
                status=ComponentStatusType.UNHEALTHY,
                message="1 queue stuck",
                metadata={"queues": {"system": {"queued": 40}}},
            ),
        ),
    )
)


def use_status(
    monkeypatch: pytest.MonkeyPatch, status: SystemStatus, note: str | None = None
) -> None:
    """``status`` as the app's health, and why it is partial where it is."""

    async def live() -> tuple[SystemStatus, str | None]:
        return status, note

    monkeypatch.setattr(live_status, "live_status", live)
