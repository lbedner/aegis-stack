"""The Python a project is made for: ``init --python-version``, and the
files of the project that name it."""

from pathlib import Path

import pytest

from tests.core._compose import render

from .conftest import GenerationCalls
from .test_utils import (
    run_aegis_command,
    run_aegis_init,
)

FILES = {
    ".python-version": "{0}",
    "pyproject.toml": 'requires-python = ">={0},<3.15"',
    "Dockerfile": "FROM python:{0}-slim",
}


@pytest.mark.parametrize(
    ("asked", "version"),
    [
        (None, "3.14"),
        ("3.11", "3.11"),
        ("3.12", "3.12"),
        ("3.13", "3.13"),
        ("3.14", "3.14"),
    ],
)
def test_a_project_names_the_version_asked_for(
    asked: str | None,
    version: str,
    init_without_generation: GenerationCalls,
    tmp_path: Path,
) -> None:
    result = run_aegis_init("any-python", output_dir=tmp_path, python_version=asked)
    assert result.success, result.stderr
    ((generator, _),) = init_without_generation
    named = generator.get_template_context()["python_version"]
    for file, line in FILES.items():
        rendered = render(f"{file}.jinja", python_version=named)
        assert line.format(version) in rendered.splitlines()


@pytest.mark.parametrize("version", ["3.10", "invalid"])
@pytest.mark.usefixtures("init_without_generation")
def test_a_version_not_supported_is_refused(version: str) -> None:
    result = run_aegis_command("init", "any-python", "--python-version", version)
    assert result.returncode == 1
    assert result.stderr == (
        f"Invalid Python version '{version}'. Must be one of: 3.11, 3.12, 3.13, 3.14\n"
    )
