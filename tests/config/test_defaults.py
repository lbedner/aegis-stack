"""The Python versions Aegis supports, read from its pyproject.toml, and the
git tag of one of its own versions."""

from pathlib import Path

import pytest

from aegis.config import defaults
from aegis.config.defaults import (
    DEFAULT_PYTHON_VERSION,
    SUPPORTED_PYTHON_VERSIONS,
    _generate_supported_versions,
    _parse_python_version_bounds,
    version_to_git_tag,
)

EVERY = ["3.11", "3.12", "3.13", "3.14"]


def test_the_versions_aegis_supports() -> None:
    assert _parse_python_version_bounds() == (EVERY[0], EVERY[-1])
    assert SUPPORTED_PYTHON_VERSIONS == EVERY
    assert SUPPORTED_PYTHON_VERSIONS[-1] == DEFAULT_PYTHON_VERSION


@pytest.mark.parametrize(
    ("pyproject", "bounds"),
    [
        # The upper bound itself is not supported.
        ('[project]\nrequires-python = ">=3.12,<3.15"\n', ("3.12", "3.14")),
        ('[project]\nrequires-python = ">=3.12"\n', ("3.12", "3.12")),
        # An installed package has no pyproject.toml beside it.
        (None, ("3.11", "3.14")),
    ],
)
def test_the_bounds_a_pyproject_sets(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    pyproject: str | None,
    bounds: tuple[str, str],
) -> None:
    monkeypatch.setattr(defaults, "__file__", str(tmp_path / "aegis/config/it.py"))
    if pyproject is not None:
        (tmp_path / "pyproject.toml").write_text(pyproject)
    assert _parse_python_version_bounds() == bounds


@pytest.mark.parametrize(
    ("oldest", "newest", "versions"),
    [
        ("3.11", "3.13", ["3.11", "3.12", "3.13"]),
        ("3.10", "3.14", ["3.10", "3.11", "3.12", "3.13", "3.14"]),
        ("3.13", "3.13", ["3.13"]),
        # No telling what is between them.
        ("3.14", "4.0", EVERY),
        ("invalid", "also-invalid", EVERY),
        ("3.x", "3.y", EVERY),
    ],
)
def test_the_versions_between_two(
    oldest: str, newest: str, versions: list[str]
) -> None:
    assert _generate_supported_versions(oldest, newest) == versions


@pytest.mark.parametrize(
    ("version", "tag"),
    [
        ("0.5.4", "v0.5.4"),
        ("0.6.0rc1", "v0.6.0-rc1"),
        ("1.0.0rc10", "v1.0.0-rc10"),
        ("0.7.0alpha1", "v0.7.0-alpha1"),
        ("0.7.0beta2", "v0.7.0-beta2"),
        ("0.8.0dev1", "v0.8.0-dev1"),
        # A tag, or half of one, is not tagged again: ``aegis update
        # --to-version v0.7.0-rc1`` looked for ``vv0.7.0-rc1``.
        ("0.6.0-rc1", "v0.6.0-rc1"),
        ("v0.7.0-rc1", "v0.7.0-rc1"),
        ("v0.7.0rc1", "v0.7.0-rc1"),
        ("v0.5.4", "v0.5.4"),
    ],
)
def test_the_tag_of_a_version(version: str, tag: str) -> None:
    assert version_to_git_tag(version) == tag
