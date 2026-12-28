"""``insights[sources...]``: which sources are asked for, and what is refused."""

import pytest

from aegis.core.insights_service_parser import (
    InsightsServiceConfig,
    is_insights_service_with_options,
    parse_insights_service_config,
)


@pytest.mark.parametrize(
    ("asked", "sources"),
    [
        ("insights", ["github", "pypi"]),
        ("insights[]", ["github", "pypi"]),
        ("insights[github]", ["github"]),
        ("insights[plausible]", ["plausible"]),
        ("insights[reddit]", ["reddit"]),
        (
            "insights[github,pypi,plausible,reddit]",
            ["github", "pypi", "plausible", "reddit"],
        ),
        # In any case, with any space around it.
        ("insights[ github , plausible ]", ["github", "plausible"]),
        ("insights[GitHub,PyPI]", ["github", "pypi"]),
        ("  insights[github]  ", ["github"]),
    ],
)
def test_the_sources_asked_for(asked: str, sources: list[str]) -> None:
    assert parse_insights_service_config(asked).sources == sources


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ("insights[github,stripe]", "Unknown value 'stripe'.*Valid sources"),
        ("insights[github,github]", r"Duplicate value\(s\) for 'sources'.*github"),
        ("auth[basic]", "Expected 'insights'"),
        ("insights_extra", "Expected 'insights'"),
        ("insights[github", "Malformed brackets"),
    ],
)
def test_what_is_refused(asked: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_insights_service_config(asked)


def test_each_default_is_its_own_list() -> None:
    for make in (
        InsightsServiceConfig,
        lambda: parse_insights_service_config("insights"),
    ):
        make().sources.append("plausible")
        assert make().sources == ["github", "pypi"]


@pytest.mark.parametrize(
    ("asked", "has"),
    [
        ("insights", False),
        ("auth[basic]", False),
        ("insights[]", True),
        ("insights[github,pypi]", True),
        ("  insights[github]  ", True),
    ],
)
def test_whether_it_names_options(asked: str, has: bool) -> None:
    assert is_insights_service_with_options(asked) is has
