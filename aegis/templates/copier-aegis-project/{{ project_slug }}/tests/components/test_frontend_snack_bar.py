"""The snackbars: one shape, told apart by title and accent."""

from unittest.mock import MagicMock

import flet as ft
import pytest

from app.components.frontend.controls.snack_bar import (
    BaseSnackBar,
    ErrorSnackBar,
    InfoSnackBar,
    SuccessSnackBar,
    WarningSnackBar,
)
from app.components.frontend.theme import AegisTheme as Theme


def _shown(bar: BaseSnackBar) -> tuple[list[str], str]:
    """Its lines of text and the color of its icon's circle."""
    circle, body = bar.content.content.controls
    return [line.value for line in body.content.controls], circle.bgcolor


@pytest.mark.parametrize(
    ("kind", "title", "accent"),
    [
        (SuccessSnackBar, "Success", Theme.Colors.PRIMARY),
        (ErrorSnackBar, "Error", Theme.Colors.ERROR),
        (WarningSnackBar, "Warning", Theme.Colors.WARNING),
        (InfoSnackBar, "Notice", ft.Colors.ON_SURFACE_VARIANT),
    ],
)
def test_each_kind_has_a_title_and_an_accent_of_its_own(
    kind: type[BaseSnackBar], title: str, accent: str
) -> None:
    bar = kind("It happened.")

    assert _shown(bar) == ([title, "It happened."], accent)
    assert bar.duration == 4000


def test_a_title_can_be_given() -> None:
    assert _shown(SuccessSnackBar("ok", title="Saved"))[0] == ["Saved", "ok"]


def test_a_kind_can_be_made_of_the_base() -> None:
    class CustomSnack(BaseSnackBar):
        accent = "#123456"
        title = "Custom"

    assert _shown(CustomSnack("hi")) == (["Custom", "hi"], "#123456")


def test_it_opens_on_a_page_and_keeps_no_hold_of_it() -> None:
    page = MagicMock()
    bar = InfoSnackBar("hello")

    bar.launch(page)

    page.open.assert_called_once_with(bar)
    assert page not in vars(bar).values()
