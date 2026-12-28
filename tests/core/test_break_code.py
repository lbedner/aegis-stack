"""``scripts/break_code.py``: breaks a project's code one place at a time, and
lists the breaks its tests do not catch."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import break_code
from tests._files import write_tree

SCRIPT = Path(__file__).parents[2] / "scripts/break_code.py"
SHOP = """
from app.limits import LIMIT


def held(n: int) -> bool:
    return n > LIMIT


def run_only(n: int) -> int:
    return n + 1


def alone(n: int) -> int:
    return n - 1
"""
TESTS = """
import pytest

from app import shop


# A group is run on one worker, which writes its name after the test's.
@pytest.mark.xdist_group("shop")
def test_held():
    assert [shop.held(n) for n in (10, 11, 12)] == [False, True, True]


def test_run_only():
    shop.run_only(1)
"""


@pytest.fixture
def project(tmp_path: Path) -> Path:
    write_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/shop.py": SHOP,
            "app/limits.py": "LIMIT = 10\n",
            "tests/test_shop.py": TESTS,
            "pytest.ini": "[pytest]\npythonpath = .\n",
        },
    )
    return tmp_path


def _run(project: Path, *args: str) -> subprocess.CompletedProcess[str]:
    pytest_here = f"{sys.executable} -m pytest"
    return subprocess.run(
        [sys.executable, str(SCRIPT), "app", "--pytest", pytest_here, *args],
        cwd=project,
        # A worker for each of the machine's cores is for a suite, not three tests.
        env=os.environ | {"PYTEST_XDIST_AUTO_NUM_WORKERS": "2"},
        capture_output=True,
        text=True,
    )


def test_a_break_is_caught_or_missed_or_out_of_every_tests_reach(project: Path) -> None:
    done = _run(project, "--json", "out.json")

    assert done.returncode == 0, done.stderr
    found = json.loads((project / "out.json").read_text())
    how = {(b["line"], b["broken"]): b["outcome"] for b in found}
    assert how == {
        # Nothing calls it: the tests of what imports it do.
        (1, "11"): "caught",
        (6, "n >= LIMIT"): "caught",
        (6, "return None"): "caught",
        (10, "n - 1"): "missed",
        (10, "2"): "missed",
        (10, "return None"): "missed",
        (14, "n + 1"): "not reached",
        (14, "2"): "not reached",
        (14, "return None"): "not reached",
    }
    assert "3 of 9 breaks caught" in done.stdout
    assert "app/shop.py:10: n + 1 -> n - 1 (missed)" in done.stdout
    # The project itself is never written to.
    assert (project / "app/shop.py").read_text() == SHOP


def test_the_same_seed_makes_the_same_breaks(project: Path) -> None:
    said = [_run(project, "--count", "4", "--seed", s).stdout for s in ("1", "1", "2")]

    assert said[0] == said[1] != said[2]
    assert "of 4 breaks" in said[0]


@pytest.mark.parametrize(
    "body",
    [
        "assert shop.run_only(1) == 5",
        # Only once it is asked about a break.
        "assert shop.run_only(1) and 'BREAK_NAME' not in os.environ",
    ],
)
def test_a_test_that_fails_unbroken_catches_nothing(project: Path, body: str) -> None:
    with (project / "tests/test_shop.py").open("a") as file:
        file.write(f"\n\ndef test_bad():\n    import os\n\n    {body}\n")

    done = _run(project)

    assert "tests/test_shop.py::test_bad" in done.stderr
    assert "3 of 9 breaks caught" in done.stdout


def test_a_break_that_signals_the_script_does_not_end_it(project: Path) -> None:
    """``os.kill(pid, 0)`` asks if a process is alive: one more hangs it up."""
    alive = "import os\n\n\ndef alive(pid):\n    os.kill(pid, 0)\n"
    (project / "app/shop.py").write_text(alive)
    (project / "tests/test_shop.py").write_text(
        "import os\n\nfrom app import shop\n\n\n"
        "def test_alive():\n    shop.alive(os.getppid())\n"
    )

    done = _run(project, "--only", "app/shop.py")

    assert done.returncode == 0
    assert "app/shop.py:5: 0 -> 1 (missed)" in done.stdout


def test_tests_that_never_end_do_not_run_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``uv run`` starts them, and is not them: stopping it has to reach them."""
    monkeypatch.setattr(break_code, "SECONDS", 3)
    pid = tmp_path / "pid"
    code = f"import os; open({str(pid)!r}, 'w').write(str(os.getpid()))\nwhile 1: pass"
    in_uv = ["uv", "run", "--no-project", "--python", sys.executable]
    suite = break_code.Suite([*in_uv, "python", "-c", code], tmp_path, tmp_path)

    assert suite._fails("app/shop.py", tmp_path / "0.py", []) == []

    with pytest.raises(ProcessLookupError):
        os.kill(int(pid.read_text()), signal.SIGKILL)


def test_a_break_not_every_test_was_asked_about_is_not_called_missed(
    project: Path,
) -> None:
    """The closest tests are asked first, and there may be no time for more."""
    with (project / "tests/test_shop.py").open("a") as file:
        file.write("\n\ndef test_ran_too():\n    shop.run_only(1)\n")

    done = _run(project, "--budget", "0")

    assert "app/shop.py:10: n + 1 -> n - 1 (not settled)" in done.stdout
    assert "0 missed, 3 not settled" in done.stdout
    assert "3 missed, 0 not settled" in _run(project).stdout
