"""The health report as the terminal draws it, and what it reads."""

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from rich.text import Text

from app.cli import health, health_display, theme
from app.cli.health_messages import _translate_health_msg
from app.services.system.models import (
    ComponentStatus,
    ComponentStatusType,
    DetailedHealthResponse,
)


def _part(
    name: str,
    status: ComponentStatusType = ComponentStatusType.HEALTHY,
    **subs: ComponentStatus,
) -> ComponentStatus:
    return ComponentStatus(
        name=name, status=status, message=f"{name} says", sub_components=subs
    )


def _response(status: str, **fields: Any) -> DetailedHealthResponse:
    return DetailedHealthResponse(
        **{
            "healthy": status == "healthy",
            "status": status,
            "service": "app",
            "version": "0.1.0",
            "components": {"aegis": _part("aegis")},
            "system_info": {},
            "timestamp": "2026-11-05T00:00:00+00:00",
            "healthy_components": [],
            "unhealthy_components": [],
            "health_percentage": 100.0,
            **fields,
        }
    )


def _report(response: DetailedHealthResponse, detailed: bool = True) -> str:
    with health_display.console.capture() as captured:
        health_display._display_health_status(response, detailed)
    return captured.get()


@pytest.mark.parametrize(
    ("status", "says", "never"),
    [
        ("healthy", "Healthy", "Unhealthy"),
        ("warning", "Warning", "Unhealthy"),
        ("info", "Info", "Unhealthy"),
        ("unhealthy", "Unhealthy", "Warning"),
    ],
)
def test_the_overall_line_says_the_status_the_api_sent(
    status: str, says: str, never: str
) -> None:
    head = _report(_response(status)).split("Timestamp")[0]
    assert f"Overall Status: {says}" in head
    assert never not in head


def test_labels_take_their_colon_from_the_locale() -> None:
    shown = _report(_response("healthy", system_info={"python_version": "3.13.1"}))
    assert ": 3.13.1" in shown
    assert "：" not in shown
    assert (
        _translate_health_msg("Load testing and performance testing: 10 processing")
        == "Load testing and performance testing: 10 processing"
    )


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("Aegis Stack application", "Aegis Stack Anwendung"),
        ("Memory usage: 41.5%", "Speichernutzung: 41.5%"),
        ("2/3 workers active", "2/3 Worker aktiv"),
        ("FastAPI backend active: 12 routes", "FastAPI-Backend aktiv"),
        (
            "Image and file processing: idle, 3 queued, 4 failed (1.5%)",
            "Bild- und Dateiverarbeitung: Leerlauf, 3 in Warteschlange, "
            "4 fehlgeschlagen (1.5%)",
        ),
        # A queue of the project's own has no words to translate its name by.
        ("Mine: idle, 3 queued", "Mine: Leerlauf, 3 in Warteschlange"),
        ("Something of a plugin's", "Something of a plugin's"),
    ],
)
def test_a_message_is_shown_in_the_users_language(said: str, shown: str) -> None:
    from app.i18n.registry import set_locale

    set_locale("de")
    try:
        assert _translate_health_msg(said) == shown
    finally:
        set_locale("en")


@pytest.mark.parametrize(
    ("statuses", "says", "color"),
    [
        ("healthy healthy", "2 healthy", theme.ACCENT),
        ("healthy warning", "1 healthy, 1 warning", theme.WARNING),
        ("warning warning info", "2 warnings, 1 info", theme.WARNING),
        ("healthy info", "1 healthy, 1 info", "dim"),
        ("unhealthy warning", "1 warning, 1 unhealthy", theme.ERROR),
        ("", "0 components", theme.ACCENT),
    ],
)
def test_the_components_are_counted_in_the_color_of_the_worst(
    statuses: str, says: str, color: str
) -> None:
    parts = {
        f"part{n}": _part(f"part{n}", ComponentStatusType(status))
        for n, status in enumerate(statuses.split())
    }

    line = Text.from_markup(health_display._group_line("health.title", parts))

    assert line.plain.endswith(f" {says}")
    assert [str(span.style) for span in line.spans] == [f"bold {color.lower()}"]


def test_only_the_detailed_report_has_what_each_part_measured() -> None:
    """The scheduler's own as its tasks, any other's as it is."""
    due = [
        {"name": "Backup", "next_run": "2026-01-02T03:04:00Z"},
        {"id": "sync", "next_run": None},
        {"name": "Nightly", "next_run": "", "status": "paused"},
    ]
    counts = {"total_tasks": 3, "active_tasks": 2, "paused_tasks": 1}
    cache, scheduler = _part("cache"), _part("scheduler")
    cache.metadata = {"keys": 7}
    scheduler.metadata = counts | {"upcoming_tasks": due}
    root = _part("aegis", cache=cache, scheduler=scheduler)
    answer = _response(
        "healthy", components={"aegis": root}, system_info={"python_version": "3.13.1"}
    )

    detailed, plain = _report(answer), _report(answer, detailed=False)

    measured = [
        '({"keys":7})',
        "Total: 3, Active: 2, Paused: 1",
        "Backup - Next: 2026-01-02 03:04 UTC",
        "sync - Next: Unknown",
        "Nightly - Paused",
        "3.13.1",
    ]
    assert [text for text in measured if text not in detailed] == []
    assert [text for text in measured if text in plain] == []


@pytest.mark.parametrize("engine", ["Ollama", "llama.cpp"])
def test_an_engine_message_translates_whichever_engine_it_names(engine: str) -> None:
    """The inference health names the app's engine (``engine.LABEL``)."""
    from app.i18n.registry import set_locale

    set_locale("de")
    try:
        assert _translate_health_msg(f"{engine} server not reachable") == (
            f"{engine}-Server nicht erreichbar"
        )
        assert _translate_health_msg(
            f"{engine} running but no models installed"
        ) == (f"{engine} läuft, aber keine Modelle installiert")
    finally:
        set_locale("en")


def test_tree_guides_hold_under_a_warning_parent() -> None:
    warning = ComponentStatusType.WARNING
    backend = _part("backend", warning, memory=_part("memory", warning))
    groups = _part("components", warning, backend=backend, cache=_part("cache"))
    root = _part("aegis", warning, components=groups, services=_part("services"))
    lines = _report(_response("warning", components={"aegis": root})).splitlines()

    def line(name: str) -> str:
        return next(ln for ln in lines if f" {name} " in ln and "──" in ln)

    assert line("components").startswith("   ├── ")
    assert line("backend").startswith("   │   ├── ")
    assert line("memory").startswith("   │   │   └── ")
    assert line("cache").startswith("   │   └── ")
    assert line("services").startswith("   └── ")


@pytest.mark.asyncio
async def test_plain_status_draws_the_components_too() -> None:
    """``/health/`` is a liveness probe: its components are always empty, so
    the plain report drew "0 components" and an empty tree on a healthy stack."""
    root = _part("aegis", components=_part("components", cache=_part("cache")))
    answer = _response("healthy", components={"aegis": root})
    with patch.object(health, "get_health_data", AsyncMock(return_value=answer)):
        with health_display.console.capture() as captured:
            await health.health_status(detailed=False, json_output=False)
    assert "cache" in captured.get()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "passes"),
    [("healthy", True), ("info", True), ("warning", True), ("unhealthy", False)],
)
async def test_the_probe_fails_only_on_unhealthy(status: str, passes: bool) -> None:
    """It read ``/health/``, which answers healthy whenever the process is up."""
    answer = _response(status)
    with patch.object(health, "get_health_data", AsyncMock(return_value=answer)):
        assert await health.is_system_healthy() is passes


@pytest.mark.asyncio
async def test_the_probe_fails_when_the_api_does_not_answer() -> None:
    failed = AsyncMock(side_effect=ConnectionError("refused"))
    with patch.object(health, "get_health_data", failed):
        assert await health.is_system_healthy() is False
