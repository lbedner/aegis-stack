"""marko, which the markdown filter imports, ships wherever markdown is
rendered. What the filter does is tested in the generated project
(``tests/web/test_filters.py``)."""

import pytest

from tests.core._compose import pyproject


@pytest.mark.parametrize(
    ("htmx", "ai"), [(True, False), (True, True), (False, True), (False, False)]
)
def test_marko_ships_wherever_markdown_is_rendered(htmx: bool, ai: bool) -> None:
    """Every htmx stack without AI once died on ``No module named 'marko'``."""
    data = pyproject(include_htmx=htmx, include_ai=ai)
    dependencies = data["project"]["dependencies"]
    assert sum("marko" in each for each in dependencies) == (htmx or ai)
