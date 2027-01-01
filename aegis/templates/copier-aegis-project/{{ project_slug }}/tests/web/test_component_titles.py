"""One registry names components and services for every frontend."""

import pytest

from app.services.system.ui import get_component_title


@pytest.mark.parametrize(
    ("name", "title"),
    [
        ("backend", "Server"),
        ("frontend", "Flet Frontend"),
        # One it does not know (a plugin's) is its own name, as words.
        ("my-plugin_thing", "My Plugin Thing"),
        ("service_my_plugin", "My Plugin"),
    ],
)
def test_a_part_goes_by_its_title(name: str, title: str) -> None:
    assert get_component_title(name) == title
