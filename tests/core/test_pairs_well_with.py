"""What the guided setup says of a part: "Requires" and "Pairs well with".

Both are read from the specs: what it requires, and what it recommends with
whatever requires or recommends it.
"""

import pytest

from aegis.core.components import COMPONENTS, CORE_COMPONENTS
from aegis.core.plugins.spec import pairs_well_with, required_names
from aegis.core.services import SERVICES
from tests._plugins import plugin

PARTS = {**COMPONENTS, **SERVICES}


@pytest.mark.parametrize(
    ("part", "requires", "pairs", "never"),
    [
        ("database", [], {"auth", "blog"}, set()),
        ("redis", [], {"worker"}, set()),
        # What it cannot do without is no suggestion.
        ("worker", ["redis"], set(), {"redis"}),
    ],
)
def test_what_is_said_of_a_part(
    part: str, requires: list[str], pairs: set[str], never: set[str]
) -> None:
    spec = PARTS[part]
    assert required_names(spec, exclude=CORE_COMPONENTS) == requires
    found = set(pairs_well_with(spec, [*PARTS.values()], exclude=CORE_COMPONENTS))
    assert pairs <= found and not never & found


def test_no_part_is_paired_with_itself_or_what_every_project_has() -> None:
    for name, spec in PARTS.items():
        found = pairs_well_with(spec, [*PARTS.values()], exclude=CORE_COMPONENTS)
        assert not {name, *CORE_COMPONENTS} & set(found), name


def test_a_requirement_is_named_once_without_its_options() -> None:
    spec = plugin(
        recommended_components=["redis"],
        required_components=["redis", "database[postgres]"],
    )
    assert required_names(spec) == ["redis", "database"]
    assert pairs_well_with(spec, []) == []
