"""``aegis`` itself: its help, its version, and the components ``init`` takes
or refuses."""

from pathlib import Path

import pytest

from aegis import __version__

from .conftest import GenerationCalls
from .test_utils import run_aegis_command, run_cli_help_command, strip_ansi_codes


@pytest.mark.parametrize(
    ("command", "texts"),
    [
        (
            [],
            [
                "Aegis Stack - Production-ready Python foundation",
                "│ version ",
                "│ init ",
            ],
        ),
        (
            ["init"],
            [
                "Initialize a new Aegis Stack project",
                "│ --components ",
                "redis,worker,scheduler",
                "--no-interactive ",
                "│ --force ",
                # Guided is the interactive default; --quick is the way back
                # to the one-line prompts.
                "│ --guided ",
                "--quick ",
            ],
        ),
    ],
)
def test_what_help_names(command: list[str], texts: list[str]) -> None:
    result = run_cli_help_command(*command, "--help")
    assert result.success, result.stderr
    shown = strip_ansi_codes(result.stdout)
    assert [text for text in texts if text not in shown] == []


def test_the_version_is_shown() -> None:
    result = run_cli_help_command("version")
    assert result.success, result.stderr
    assert result.stdout == f"Aegis Stack CLI v{__version__}\n"


@pytest.mark.parametrize(
    ("components", "built", "says"),
    [
        ("redis", ["redis"], []),
        ("scheduler", ["scheduler"], []),
        ("worker", ["redis", "worker"], ["Auto-added dependencies: redis"]),
        (
            "scheduler,worker",
            ["redis", "scheduler", "worker"],
            ["Auto-added dependencies: redis"],
        ),
        (
            "scheduler[sqlite]",
            ["database[sqlite]", "scheduler[sqlite]"],
            [
                "Auto-added dependencies: database[sqlite]",
                "Auto-detected: Scheduler with sqlite persistence",
            ],
        ),
    ],
)
def test_components_are_built_with_what_they_need(
    components: str,
    built: list[str],
    says: list[str],
    init_without_generation: GenerationCalls,
    tmp_path: Path,
) -> None:
    where = ["--output-dir", str(tmp_path)]
    result = run_aegis_command(
        "init", "any", "--components", components, "--no-interactive", "--yes", *where
    )
    assert result.success, result.stderr
    ((generator, _),) = init_without_generation
    assert generator.components == ["backend", "frontend", *built]
    lines = result.stdout.splitlines()
    assert [line for line in lines if line.startswith("Auto-")] == says


@pytest.mark.parametrize(
    ("args", "code", "why"),
    [
        (["any", "--components", "nope"], 1, "Unknown component: nope\n"),
        (
            ["any", "--components", "scheduler,nope,worker"],
            1,
            "Unknown component: nope\n",
        ),
        ([], 2, "Missing argument 'project_name'."),
    ],
)
def test_what_init_refuses(
    args: list[str], code: int, why: str, init_without_generation: GenerationCalls
) -> None:
    result = run_aegis_command("init", *args)
    assert result.returncode == code
    assert why in result.stderr
    assert init_without_generation == []
