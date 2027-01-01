"""A plugin names itself once, in health metadata, and every dashboard
surface honours it.

A plugin is not in the component registry the stack view and the
architecture diagram look their labels up in, so both fell back to the
raw health id: the stack view showed a blank description and the diagram
showed "Service Crawler" for a crawl4ai plugin. The convention a health
check follows is to put ``subtitle`` (and optionally ``version``) in its
metadata; these are the surfaces that have to read it.
"""

from collections.abc import Callable

import pytest

from app.components.frontend.dashboard.diagram.diagram_node import DiagramNode
from app.components.frontend.dashboard.status_overview import (
    get_component_display_info,
)
from app.services.system.models import ComponentStatus, ComponentStatusType
from app.services.system.ui import get_component_subtitle
from tests.components.frontend._tree import texts

PLUGIN_ID = "service_Crawler"


def _stack_view(status: ComponentStatus) -> list[str]:
    return [get_component_display_info(PLUGIN_ID, status)[1]]


def _diagram(status: ComponentStatus) -> list[str]:
    return texts(DiagramNode(PLUGIN_ID, status))


@pytest.mark.parametrize("surface", [_stack_view, _diagram])
@pytest.mark.parametrize(
    ("metadata", "shown"),
    [
        ({"subtitle": "Crawl4AI", "version": "0.9.3"}, "Crawl4AI 0.9.3"),
        ({"subtitle": "Crawl4AI"}, "Crawl4AI"),
        # Nothing declared: read from its health id, never the id itself.
        ({}, "Service Crawler"),
    ],
    ids=["named", "no version", "nameless"],
)
def test_every_surface_shows_the_name_a_plugin_declares(
    surface: Callable[[ComponentStatus], list[str]],
    metadata: dict[str, object],
    shown: str,
) -> None:
    status = ComponentStatus(
        name="Crawler",
        status=ComponentStatusType.HEALTHY,
        message="OK",
        metadata=metadata,
    )
    assert shown in surface(status)
    assert get_component_display_info(PLUGIN_ID, status)[0] == "Crawler"


def test_a_component_that_declares_nothing_has_its_registry_label() -> None:
    assert get_component_subtitle("cache", {}) == "Redis"
