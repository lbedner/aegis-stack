"""What a view must say for itself: how it is entered and refreshed."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.components.frontend.controls.views.base import BaseView


async def _enter(self: BaseView, params: dict[str, Any]) -> None:
    return None


async def _refresh(self: BaseView) -> None:
    return None


@pytest.mark.parametrize(
    ("says", "missing"),
    [({"on_refresh": _refresh}, "on_enter"), ({"on_enter": _enter}, "on_refresh")],
)
def test_a_view_without_one_of_them_is_not_made(
    says: dict[str, Any], missing: str
) -> None:
    view = type("View", (BaseView,), says)

    with pytest.raises(TypeError, match=missing):
        view(page=MagicMock(), route="/test")


async def test_one_with_both_has_its_page_and_nothing_to_do_on_leaving() -> None:
    page = MagicMock()
    view = type("View", (BaseView,), {"on_enter": _enter, "on_refresh": _refresh})(
        page=page, route="/test"
    )

    await view.on_leave()

    assert (view.page, view.route) == (page, "/test")
