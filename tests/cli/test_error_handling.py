"""What ``aegis init`` says to input it cannot use, and what it lets pass.

Its handling of the input, not the project: an accepted init stops at
generation.
"""

import re
from pathlib import Path

import pytest

from aegis.constants import AnswerKeys, ComponentNames
from aegis.core import copier_manager
from aegis.core.components import COMPONENTS

from .conftest import GenerationCalls
from .test_utils import run_aegis_command, run_aegis_init, strip_ansi_codes

BAD_NAME = (
    "Invalid project name. Only letters, numbers, hyphens, and underscores are allowed."
)


@pytest.mark.parametrize(
    ("name", "components", "why"),
    [
        ("demo", ["nosql"], ["Unknown component: nosql"]),
        # No guess at what was meant: a near miss and a capital are unknown.
        ("demo", ["schedul"], ["Unknown component: schedul"]),
        ("demo", ["Worker"], ["Unknown component: Worker"]),
        (
            "demo",
            ["invalid1", "invalid2", "worker"],
            ["Unknown component: invalid1", "Unknown component: invalid2"],
        ),
        ("demo", ["", "worker"], ["Empty component name is not allowed"]),
        ("", [], [BAD_NAME]),
        ("test-project!@#", [], [BAD_NAME]),
        ("test-ünicode", [], [BAD_NAME]),
        ("aegis", [], ["'aegis' is a reserved name."]),
        ("a" * 51, [], ["Project name too long. Maximum 50 characters allowed."]),
    ],
)
def test_what_is_refused(
    name: str,
    components: list[str],
    why: list[str],
    tmp_path: Path,
    init_without_generation: GenerationCalls,
) -> None:
    result = run_aegis_init(name, components, tmp_path)

    assert result.returncode == 1
    assert strip_ansi_codes(result.stderr).splitlines() == why
    assert init_without_generation == []


@pytest.mark.parametrize(
    ("name", "components", "built"),
    [
        ("Test-Mixed-Case", [], []),
        ("a" * 50, [], []),
        # Named twice is named once.
        (
            "demo",
            ["worker", "worker", "scheduler"],
            ["redis", "scheduler", "worker"],
        ),
        ("demo", ["worker"] * 10, ["redis", "worker"]),
    ],
)
def test_what_is_let_pass(
    name: str,
    components: list[str],
    built: list[str],
    tmp_path: Path,
    init_without_generation: GenerationCalls,
) -> None:
    result = run_aegis_init(name, components, tmp_path)

    assert result.returncode == 0
    [(asked, _)] = init_without_generation
    assert asked.project_name == name
    assert asked.components == ["backend", "frontend", *built]


@pytest.mark.parametrize(("name", "slug"), [("demo", "demo"), ("demo_app", "demo-app")])
def test_a_directory_that_exists_is_left_alone(
    name: str, slug: str, tmp_path: Path, init_without_generation: GenerationCalls
) -> None:
    project = tmp_path / slug
    project.mkdir()
    result = run_aegis_init(name, output_dir=tmp_path, force=False)

    assert result.returncode == 1
    assert strip_ansi_codes(result.stderr).splitlines() == [
        f"Directory '{project}' already exists",
        "   Use --force to overwrite or choose a different name",
    ]
    assert project.is_dir()
    assert init_without_generation == []


def test_location_names_the_generated_folder(
    tmp_path: Path, init_without_generation: GenerationCalls
) -> None:
    result = run_aegis_init("Demo_App", output_dir=tmp_path, force=False)

    assert result.returncode == 0
    assert (
        f"Location: {tmp_path.resolve() / 'demo-app'}"
        in strip_ansi_codes(result.stdout).splitlines()
    )
    [(asked, _)] = init_without_generation
    assert asked.project_name == "Demo_App"


def test_force_replaces_only_the_generated_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        copier_manager, "run_post_generation_tasks", lambda *a, **kw: None
    )
    project = tmp_path / "demo-app"
    project.mkdir()
    stale_file = project / "stale.txt"
    stale_file.touch()
    unrelated = tmp_path / "demo_app"
    unrelated.mkdir()
    unrelated_file = unrelated / "keep.txt"
    unrelated_file.write_text("keep me", encoding="utf-8")

    result = run_aegis_init("demo_app", output_dir=tmp_path, force=True, dev=True)

    assert result.success, f"{result.stdout}\n{result.stderr}"
    assert (
        f"Removing existing directory: {project}"
        in strip_ansi_codes(result.stdout).splitlines()
    )
    assert not stale_file.exists()
    assert (project / AnswerKeys.ANSWERS_FILENAME).is_file()
    assert unrelated_file.read_text(encoding="utf-8") == "keep me"


def test_help_names_the_commands_and_the_components() -> None:
    result = run_aegis_command("--help")

    assert result.returncode == 0
    shown = strip_ansi_codes(result.stdout)
    assert re.search(r"│ init +Initialize a new Aegis Stack project", shown)
    assert re.search(r"│ components +List available components", shown)
    words = " ".join(shown.split())
    assert f"Components: {', '.join(ComponentNames.INFRASTRUCTURE_ORDER)}" in words
    # Rich reads brackets as markup, unless they are escaped.
    assert "scheduler[sqlite]" in words


def test_every_component_is_listed() -> None:
    result = run_aegis_command("components")

    assert result.returncode == 0
    shown = strip_ansi_codes(result.stdout)
    listed = re.findall(r"^  (\w+) +- ", shown, re.MULTILINE)
    assert sorted(listed) == sorted(COMPONENTS)
