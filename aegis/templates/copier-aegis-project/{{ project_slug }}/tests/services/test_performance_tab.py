"""
Smoke tests for the Performance tab in the Backend modal.

The tab paints a loading shell in ``__init__`` and only renders the
summary cards / table after ``_load`` fetches fresh metrics from
``/api/v1/metrics/*``. To avoid needing a Flet page + session +
running backend, we drive ``_render`` directly: it's a pure
transform from (summary, endpoints) dicts to the body's child tree.
"""

import flet as ft
import pytest

from app.components.frontend.dashboard.modals.backend_modal import (
    PerformanceTab,
)
from app.services.system.models import ComponentStatus, ComponentStatusType
from tests._fake_runtime import HOSTILE_VALUES
from tests.components.frontend._tree import texts, walk


def _make_component(metadata: dict) -> ComponentStatus:
    return ComponentStatus(
        name="backend",
        status=ComponentStatusType.HEALTHY,
        message="ok",
        response_time_ms=None,
        metadata=metadata,
    )


class TestPerformanceTabConstruction:
    def test_initial_content_is_loading_shell(self) -> None:
        """Before _load runs, the tab shows a centered ProgressRing."""
        tab = PerformanceTab(_make_component({}))
        assert any(isinstance(shown, ft.ProgressRing) for shown in walk(tab))

    def test_initial_seed_from_metadata(self) -> None:
        """Snapshot from health-poll metadata is stashed for fallback."""
        tab = PerformanceTab(
            _make_component(
                {
                    "performance": {"total_requests": 7},
                    "performance_endpoints": {"GET /x": {"count": 7}},
                }
            )
        )
        assert tab._initial_summary == {"total_requests": 7}
        assert tab._initial_endpoints == {"GET /x": {"count": 7}}

    @pytest.mark.parametrize("bad", HOSTILE_VALUES, ids=repr)
    def test_a_snapshot_of_the_wrong_type_is_no_snapshot(self, bad: object) -> None:
        """``_load`` starts from it; raising there leaves the spinner up."""
        seed = {"performance": bad, "performance_endpoints": bad}
        tab = PerformanceTab(_make_component(seed))
        assert isinstance(tab._initial_summary, dict)
        assert isinstance(tab._initial_endpoints, dict)


@pytest.mark.parametrize("requests", [0, 50])
def test_with_no_endpoint_to_show_it_says_so(requests: int) -> None:
    tab = PerformanceTab(_make_component({}))

    tab._render(summary={"total_requests": requests}, endpoints={})

    assert "No requests recorded yet" in texts(tab)


class TestPerformanceTabRenderPopulated:
    def test_renders_with_data(self) -> None:
        tab = PerformanceTab(_make_component({}))
        tab._render(
            summary={
                "total_requests": 50,
                "tracked_endpoints": 2,
                "avg_ms": 25.0,
                "p95_ms": 80.0,
                "slowest_endpoint": {
                    "endpoint": "GET /users/{id}",
                    "avg_ms": 38.5,
                },
            },
            endpoints={
                "GET /users/{id}": {
                    "count": 30,
                    "avg_ms": 38.5,
                    "min_ms": 5.0,
                    "max_ms": 120.0,
                    "median_ms": 35.0,
                    "p95_ms": 95.0,
                    "p99_ms": 110.0,
                    "last_request_at": None,
                },
                "GET /health/": {
                    "count": 20,
                    "avg_ms": 5.5,
                    "min_ms": 2.0,
                    "max_ms": 12.0,
                    "median_ms": 5.0,
                    "p95_ms": 10.0,
                    "p99_ms": 11.5,
                    "last_request_at": None,
                },
            },
        )

        shown = " ".join(texts(tab))
        assert "50" in texts(tab)
        assert "/users/{id}" in shown and "/health/" in shown
