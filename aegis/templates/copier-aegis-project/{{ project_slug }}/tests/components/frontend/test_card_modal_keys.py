"""Every card opens a modal that exists.

Cards and modals meet on one string: the card's ``component_name`` is the
key the modal registers under. Three service cards shipped with a bare
name while their modals were keyed by the health-tree id, and the click
was a silent no-op for months. This walks every card so that class of
gap fails here instead.
"""

import pytest

from app.components.frontend.dashboard import cards
from app.components.frontend.dashboard.cards.card_utils.modals import (
    create_modal_for_component,
)
from app.components.frontend.dashboard.modal_registry import modal_registry
from app.components.frontend.dashboard.modals.backend_modal.routes_tab import (
    RouteTableRow,
)
from app.services.system.models import ComponentStatus, ComponentStatusType
from tests._fake_runtime import HOSTILE_VALUES, Answers, component_status
from tests.components.frontend._fakes import FakePage
from tests.components.frontend._tree import rendered

# The aggregate card expands the services group in place; it has no modal.
_NO_MODAL = {"ServicesCard"}


def test_every_card_routes_to_a_registered_modal() -> None:
    registry = modal_registry()
    for name in cards.__all__:
        if name in _NO_MODAL:
            continue
        card = getattr(cards, name)(
            ComponentStatus(
                name=name, status=ComponentStatusType.HEALTHY, message="ok", metadata={}
            )
        ).build()
        assert card.component_name in registry, (
            f"{name} opens {card.component_name!r}, which no modal registers under"
        )


def test_components_without_a_card_are_skipped_quietly() -> None:
    """Both frontends are shown through the Server card. Neither may fall
    through to the "Unknown component" placeholder, which logged a warning
    on every dashboard refresh for web_frontend."""
    from app.components.frontend.overseer.cards import create_component_card

    for name in ("frontend", "web_frontend"):
        status = ComponentStatus(
            name=name, status=ComponentStatusType.HEALTHY, message="ok", metadata={}
        )
        assert create_component_card(name, status).content is None, name


async def test_every_installed_component_has_a_card_of_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Whatever the stack registers a health check for draws a card, never
    the "Unknown component" placeholder. The browser shipped with a health
    check and no card, and logged a warning on every dashboard refresh."""
    from app.components.backend.startup.component_health import startup_hook
    from app.components.frontend.overseer.cards import create_component_card
    from app.services.system import health

    monkeypatch.setattr(health, "_health_checks", {})
    await startup_hook()

    for name in health.registered_health_names()["components"]:
        status = ComponentStatus(
            name=name, status=ComponentStatusType.HEALTHY, message="ok", metadata={}
        )
        assert "Unknown component" not in rendered(
            create_component_card(name, status)
        ), name


@pytest.mark.parametrize("bad", HOSTILE_VALUES, ids=repr)
@pytest.mark.parametrize("name", ["backend", "scheduler", "service_ai"])
def test_a_modal_opens_on_values_of_the_wrong_type(name: str, bad: object) -> None:
    """One that raises is a click that does nothing."""
    if name not in modal_registry():
        pytest.skip(f"no {name} in this stack")
    status = component_status(name)
    status.metadata = Answers(bad)
    assert create_modal_for_component(name, status, FakePage()) is not None

    routes = [
        {"path": "/x", "tags": held, "methods": held, "dependencies": held}
        for held in (bad, [bad], ["api"])
    ]
    inside = {
        "backend": {"routes": routes},
        "scheduler": {"upcoming_tasks": [{"schedule": bad, "next_run": bad}]},
    }
    if name in inside:
        status = component_status(name, **inside[name])
        assert create_modal_for_component(name, status, FakePage()) is not None


@pytest.mark.parametrize("bad", HOSTILE_VALUES, ids=repr)
def test_a_route_opens_on_values_of_the_wrong_type(bad: object) -> None:
    """Its details are built on the click, not with the modal."""
    for held in (bad, [bad]):
        row = RouteTableRow({"path": "/x", "path_params": held, "dependencies": held})
        row._build_details()
        assert row._details_built
