"""Selection is a property of regions, not of individual text controls.

Flet controls are not selectable unless a ``SelectionArea`` encloses them.
The alternative - marking each Text ``selectable=True`` - renders a
SelectableText, which owns the pointer and paints an I-beam over whatever
is clickable underneath it. So the rule is: text controls stay plain, and
every surface that shows text wraps its content in one SelectionArea.
"""

from collections.abc import Callable
from unittest.mock import MagicMock

import flet as ft
import pytest

from app.components.frontend.controls import PrimaryText, SecondaryText
from app.components.frontend.controls.dialog import StyledAlertDialog
from app.components.frontend.controls.text import BodyText, NumericText
from app.components.frontend.dashboard.modals.base_modal import BaseDetailDialog
from app.components.frontend.dashboard.modals.base_popup import BasePopup
from tests.components.frontend._tree import rendered


class TestTextControlsAreNotIndividuallySelectable:
    def test_house_text_controls_default_to_plain_text(self) -> None:
        for control in (
            PrimaryText("x"),
            SecondaryText("x"),
            BodyText("x"),
            NumericText("1"),
        ):
            assert control.selectable is False, type(control).__name__

    def test_an_explicit_override_still_wins(self) -> None:
        """A standalone block with no enclosing area can still opt in."""
        assert PrimaryText("x", selectable=True).selectable is True


@pytest.mark.parametrize(
    "surface",
    [
        lambda body: StyledAlertDialog(title="T", body=body).content,
        # An AlertDialog is its own route: the page-level region cannot
        # reach into it.
        lambda body: (
            BaseDetailDialog(
                component_data=MagicMock(), title_text="T", sections=[body]
            ).content
        ),
        lambda body: BasePopup(MagicMock(), content=body).panel.content,
    ],
    ids=["a dialog", "a detail dialog", "a popup"],
)
def test_a_surface_makes_its_whole_content_selectable(
    surface: Callable[[ft.Control], ft.Control],
) -> None:
    region = surface(ft.Text("body"))

    assert isinstance(region, ft.SelectionArea)
    assert "body" in rendered(region)
