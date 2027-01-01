"""The Overview tab: what the process is doing right now.

Four metric cards over a configuration panel, then, as htmx's Overview:
with containers to read, the server's own live charts (the Container
section's ``ui_runtime.OVERVIEW_CHARTS``); without, the host's CPU, memory
and disk meters, in their checks' status colour (``get_status_color``),
the saved thresholds' rule.
"""

import flet as ft

from app.components.frontend.controls import (
    BodyText,
    H3Text,
    SecondaryText,
)
from app.components.frontend.theme import SERIES
from app.components.frontend.theme import AegisTheme as Theme
from app.core import runtime
from app.services.system import ui_backend, ui_runtime
from app.services.system.models import ComponentStatus

from ...cards.card_metadata import metadata_number
from ...cards.card_utils import create_progress_indicator, get_status_color
from ..container_section import ContainerSection
from ..modal_sections import (
    MetricCard,
)


class OverviewTab(ft.Container):
    """Overview tab combining metrics and system resources."""

    def __init__(self, backend_component: ComponentStatus) -> None:
        """
        Initialize overview tab.

        Args:
            backend_component: ComponentStatus containing backend data
        """
        super().__init__()
        metadata = backend_component.metadata or {}
        sub_components = backend_component.sub_components or {}

        # Extract metrics
        total_routes = metadata_number(metadata, "total_routes")
        total_endpoints = metadata_number(metadata, "total_endpoints")
        total_middleware = metadata_number(metadata, "total_middleware")
        security_count = metadata_number(metadata, "security_count")
        deprecated_count = metadata_number(metadata, "deprecated_count")

        # Build metric cards; endpoints only apart from routes
        endpoints = ui_backend.endpoints_apart(total_routes, total_endpoints)
        metric_cards = [
            MetricCard(
                value=str(total_routes),
                label="Total Routes",
                color=SERIES[3],
            ),
            *(
                [
                    MetricCard(
                        value=str(endpoints),
                        label="Endpoints",
                        color=Theme.Colors.SUCCESS,
                    )
                ]
                if endpoints is not None
                else []
            ),
            MetricCard(
                value=str(total_middleware),
                label="Middleware",
                color=SERIES[1],
            ),
            MetricCard(
                value=str(security_count),
                label="Security Layers",
                color=Theme.Colors.WARNING,
            ),
        ]

        # Add deprecated count if any
        if deprecated_count > 0:
            metric_cards.append(
                MetricCard(
                    value=str(deprecated_count),
                    label="Deprecated",
                    color=SERIES[6],
                )
            )

        method_text = ui_backend.method_summary(metadata)
        page = ui_runtime.page_of(backend_component.name)
        resources = (
            [ContainerSection(page, only_charts=ui_runtime.OVERVIEW_CHARTS)]
            if page is not None and runtime.deployed()
            else _host_meters(sub_components)
        )

        self.content = ft.Column(
            [
                # API Metrics section
                ft.Row(
                    metric_cards,
                    spacing=Theme.Spacing.MD,
                ),
                ft.Container(
                    content=ft.Row(
                        [
                            SecondaryText("HTTP Methods:"),
                            BodyText(method_text or "None"),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    padding=ft.padding.symmetric(
                        horizontal=Theme.Spacing.MD, vertical=Theme.Spacing.SM
                    ),
                ),
                ft.Container(height=Theme.Spacing.MD),  # Spacer
                *resources,
            ],
            spacing=Theme.Spacing.SM,
            scroll=ft.ScrollMode.AUTO,
        )
        self.padding = ft.padding.all(Theme.Spacing.MD)


def _host_meters(sub_components: dict[str, ComponentStatus]) -> list[ft.Control]:
    """The machine it runs on, all there is without containers to read."""
    cpu_data = sub_components.get("cpu")
    memory_data = sub_components.get("memory")
    disk_data = sub_components.get("disk")

    system_metrics: list[ft.Control] = []

    # CPU metric
    if cpu_data and cpu_data.metadata:
        cpu_percent = metadata_number(cpu_data.metadata, "percent_used")
        cpu_cores = metadata_number(cpu_data.metadata, "cpu_count")
        cpu_color = get_status_color(cpu_data.status.value)
        system_metrics.append(
            create_progress_indicator(
                label=f"CPU Usage ({cpu_cores} cores)",
                value=cpu_percent,
                details=f"{cpu_percent:.1f}%",
                color=cpu_color,
            )
        )

    # Memory metric
    if memory_data and memory_data.metadata:
        memory_percent = metadata_number(memory_data.metadata, "percent_used")
        memory_total = metadata_number(memory_data.metadata, "total_gb")
        memory_available = metadata_number(memory_data.metadata, "available_gb")
        memory_used = memory_total - memory_available
        memory_color = get_status_color(memory_data.status.value)
        system_metrics.append(
            create_progress_indicator(
                label="Memory Usage",
                value=memory_percent,
                details=f"{memory_used:.1f} / {memory_total:.1f} GB",
                color=memory_color,
            )
        )

    # Disk metric
    if disk_data and disk_data.metadata:
        disk_percent = metadata_number(disk_data.metadata, "percent_used")
        disk_free = metadata_number(disk_data.metadata, "free_gb")
        disk_total = metadata_number(disk_data.metadata, "total_gb")
        disk_color = get_status_color(disk_data.status.value)
        system_metrics.append(
            create_progress_indicator(
                label="Disk Usage",
                value=disk_percent,
                details=f"{disk_free:.1f} GB free / {disk_total:.1f} GB",
                color=disk_color,
            )
        )

    return [
        H3Text("System Metrics"),
        ft.Container(
            content=ft.Column(
                system_metrics
                if system_metrics
                else [SecondaryText("No metrics available")],
                spacing=Theme.Spacing.MD,
            ),
            padding=ft.padding.symmetric(vertical=Theme.Spacing.SM),
        ),
    ]
