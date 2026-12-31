"""What ``aegis init`` needs of the terminal and the system it runs on. CI
runs this file on Windows too."""

import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from aegis.commands import init

from .test_utils import run_aegis_command

TERMINAL = SimpleNamespace(isatty=lambda: True)
PIPE = SimpleNamespace(isatty=lambda: False)


@pytest.mark.parametrize(
    ("platform", "stdin", "size", "full_screen"),
    [
        pytest.param("linux", TERMINAL, (200, 60), True, id="a roomy terminal"),
        # No ``termios`` there, which reads the full screen's keys.
        pytest.param("win32", TERMINAL, (200, 60), False, id="windows"),
        pytest.param("linux", PIPE, (200, 60), False, id="piped input"),
        pytest.param("linux", TERMINAL, (40, 60), False, id="too narrow"),
        pytest.param("linux", TERMINAL, (200, 10), False, id="too short"),
    ],
)
def test_the_full_screen_needs_a_terminal_it_can_run_in(
    monkeypatch: pytest.MonkeyPatch,
    platform: str,
    stdin: SimpleNamespace,
    size: tuple[int, int],
    full_screen: bool,
) -> None:
    here = SimpleNamespace(platform=platform, stdin=stdin, stdout=TERMINAL)
    monkeypatch.setattr(init, "sys", here)
    sized = SimpleNamespace(get_terminal_size=lambda: os.terminal_size(size))
    monkeypatch.setattr(init, "shutil", sized)
    assert init._fits_guided() is full_screen


def test_a_blueprint_is_built_where_the_full_screen_cannot_open(
    tmp_path: Path,
) -> None:
    """Its parts are the plan to confirm, not every question asked afresh."""
    result = run_aegis_command(
        "init", "bp-test", "--blueprint", "finance", "-o", str(tmp_path), says="n\n"
    )
    assert "finance" in result.stdout.partition("Services:")[2].splitlines()[0]
    assert not list(tmp_path.iterdir())


def test_a_character_the_output_cannot_carry_does_not_stop_a_command() -> None:
    """A pipe on Windows takes cp1252, which has no tree lines or star."""
    printed = subprocess.run(
        [sys.executable, "-c", "import aegis.__main__; print('\u251c\u2500 app')"],
        env=os.environ | {"PYTHONIOENCODING": "cp1252"},
        capture_output=True,
        text=True,
    )
    assert (printed.returncode, printed.stdout) == (0, "?? app\n")


def test_force_removes_a_project_with_read_only_files(tmp_path: Path) -> None:
    """Git's objects are, and Windows will not delete one as it stands."""
    kept = tmp_path / "app/.git/objects/ab"
    kept.parent.mkdir(parents=True)
    kept.write_text("")
    kept.chmod(stat.S_IREAD)
    init._remove_existing_project(tmp_path / "app")
    assert not (tmp_path / "app").exists()
