"""The README a project gets credits Aegis Stack once, with a badge."""

import re
from typing import Any

import pytest

from tests.core._compose import render
from tests.core.conftest import maximal_answers

BADGE = re.compile(r"\[!\[(?P<alt>[^\]]*)\]\((?P<image>[^)]+)\)\]\((?P<link>[^)]+)\)")


@pytest.mark.parametrize("answers", [{}, maximal_answers()], ids=["default", "maximal"])
def test_it_ends_in_one_badge_that_links_to_aegis_stack(
    answers: dict[str, Any],
) -> None:
    text = render("README.md.jinja", **answers)
    assert text.count("![") == 1
    badge = BADGE.fullmatch(text.splitlines()[-1])
    assert badge, "the last line is not a badge"
    assert badge["alt"] == "Powered by Aegis Stack"
    assert badge["image"] == (
        "https://img.shields.io/badge/Powered_by-Aegis_Stack-17CCBF"
    )
    assert badge["link"] == "https://aegis-stack.io"
    assert "Generated with" not in text
