"""The house panel: one definition of a bordered surface.

Eleven call sites across the dashboard hand-rolled the same three
properties - a 1px OUTLINE border, CARD_RADIUS, and a SURFACE background
- and then varied padding, width and height around them. Six slightly
different signatures for one visual idea, which is how a panel ends up
looking almost-but-not-quite like its neighbour.

``CardContainer`` does not cover this: it is the dashboard's component
card, and takes a ComponentStatus and wires click-to-modal. These are
plain panels inside modals.
"""

from __future__ import annotations

import flet as ft

from app.components.frontend.controls.surface_panel import SurfacePanel
from app.components.frontend.theme import AegisTheme as Theme


class TestTheChrome:
    def test_it_carries_the_house_border_radius_and_surface(self) -> None:
        panel = SurfacePanel(content=ft.Text("body"))

        assert panel.border_radius == Theme.Components.CARD_RADIUS
        assert panel.bgcolor == ft.Colors.SURFACE
        assert panel.border is not None

    def test_the_content_is_passed_through_untouched(self) -> None:
        body = ft.Text("body")

        assert SurfacePanel(content=body).content is body


class TestWhatCallersVary:
    def test_what_a_caller_leaves_out_stays_unset(self) -> None:
        """A panel that forced a default padding would change the layout
        of every site it replaced."""
        panel = SurfacePanel(content=ft.Text("x"))

        assert (panel.padding, panel.width, panel.height) == (None, None, None)

    def test_a_caller_can_size_it_and_override_the_background(self) -> None:
        """The hand-rolled panels differed only in these, and one that could
        not take them would send callers back to a raw Container, losing the
        border with it."""
        panel = SurfacePanel(
            content=ft.Text("x"),
            padding=20,
            width=940,
            height=760,
            expand=True,
            bgcolor=ft.Colors.SURFACE_TINT,
        )

        assert (panel.padding, panel.width, panel.height) == (20, 940, 760)
        assert panel.expand is True
        assert panel.bgcolor == ft.Colors.SURFACE_TINT
        assert panel.border_radius == Theme.Components.CARD_RADIUS
