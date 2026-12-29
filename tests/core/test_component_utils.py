"""A component's name with its options: ``database[sqlite]`` read, written,
and carried through a list of names."""

from typing import Any

import pytest

from aegis.constants import AnswerKeys
from aegis.core.component_utils import (
    clean_component_names,
    extract_base_component_name,
    extract_engine_info,
    find_components_with_engine,
    format_component_with_engine,
    has_engine_info,
    parse_component_name,
    restore_engine_info,
)


@pytest.mark.parametrize(
    ("name", "base", "engine"),
    [
        ("scheduler", "scheduler", None),
        ("  scheduler  ", "scheduler", None),
        ("database[]", "database", None),
        ("database[sqlite]", "database", "sqlite"),
        ("my-component_v2[postgres-14]", "my-component_v2", "postgres-14"),
        # Two option axes share one bracket; each spec validates its own.
        ("inference[ollama,docker]", "inference", "ollama,docker"),
        (f"{'a' * 100}[{'b' * 50}]", "a" * 100, "b" * 50),
    ],
)
def test_the_parts_of_a_name(name: str, base: str, engine: str | None) -> None:
    assert parse_component_name(name) == (base, engine)
    assert extract_base_component_name(name) == base
    assert extract_engine_info(name) == engine
    assert has_engine_info(name) is (engine is not None)


@pytest.mark.parametrize(
    ("name", "why"),
    [
        ("", "must be a non-empty string"),
        (None, "must be a non-empty string"),
        ("   ", "cannot be empty or whitespace"),
        ("database[sqlite", "Invalid component name format"),
        ("database]sqlite[", "Invalid component name format"),
        ("database[[sqlite]]", "Invalid component name format"),
        ("database[sqlite][postgres]", "Invalid component name format"),
        ("[sqlite]", "Invalid component name format"),
        ("123database", "Invalid component name format"),
        ("databäse[sqlite]", "Invalid component name format"),
    ],
)
def test_a_name_that_is_none(name: Any, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_component_name(name)


@pytest.mark.parametrize(
    ("base", "engine", "name"),
    [
        ("scheduler", None, "scheduler"),
        ("database", "sqlite", "database[sqlite]"),
        ("  scheduler  ", "  redis  ", "scheduler[redis]"),
    ],
)
def test_a_name_is_written(base: str, engine: str | None, name: str) -> None:
    assert format_component_with_engine(base, engine) == name


@pytest.mark.parametrize(
    ("base", "engine", "why"),
    [
        ("", "sqlite", "Base component name must be a non-empty string"),
        (None, "sqlite", "Base component name must be a non-empty string"),
        ("database", "", "Engine must be a non-empty string"),
    ],
)
def test_a_name_that_cannot_be_written(base: Any, engine: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        format_component_with_engine(base, engine)


@pytest.mark.parametrize(
    ("names", "bases"),
    [
        ([], []),
        (["redis", "scheduler"], ["redis", "scheduler"]),
        (["redis", "database[sqlite]", "worker[arq]"], ["redis", "database", "worker"]),
    ],
)
def test_names_without_their_options(names: list[str], bases: list[str]) -> None:
    assert clean_component_names(names) == bases


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("scheduler", "include_scheduler"),
        ("database[sqlite]", "include_database"),
        ("ai[pydantic-ai,sqlite,voice]", "include_ai"),
    ],
)
def test_an_answer_names_the_part_and_never_its_options(name: str, key: str) -> None:
    """One that kept the bracket matched no copier question, and every later
    update carried it forward."""
    assert AnswerKeys.include_key(name) == key


@pytest.mark.parametrize(
    ("resolved", "original", "restored"),
    [
        ([], [], []),
        (["redis"], [], ["redis"]),
        ([], ["database[sqlite]"], []),
        (["redis", "database"], ["database"], ["redis", "database"]),
        (
            ["redis", "database", "scheduler"],
            ["database[sqlite]", "scheduler"],
            ["redis", "database[sqlite]", "scheduler"],
        ),
        (
            ["database", "worker", "redis"],
            ["database[postgres]", "worker[taskiq]"],
            ["database[postgres]", "worker[taskiq]", "redis"],
        ),
    ],
)
def test_options_come_back_after_resolving(
    resolved: list[str], original: list[str], restored: list[str]
) -> None:
    assert restore_engine_info(resolved, original) == restored


@pytest.mark.parametrize(
    ("base", "found"),
    [
        ("database", ["database[sqlite]", "database[postgres]"]),
        ("redis", ["redis"]),
        ("worker", []),
    ],
)
def test_names_of_one_component(base: str, found: list[str]) -> None:
    names = ["redis", "database[sqlite]", "database[postgres]", "scheduler"]
    assert find_components_with_engine(names, base) == found
