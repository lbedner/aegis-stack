"""``aegis plugins create``: what it refuses, asks and says. What it writes:
``core/test_plugin_scaffold.py``."""

from pathlib import Path

import pytest

from .test_utils import run_aegis_command

NAME = "aegis-stack-scraper"


def _create(
    target: Path, *args: str, name: str = "scraper", says: str | None = None
) -> tuple[int, str]:
    command = ["plugins", "create", name, "--target-dir", str(target), *args]
    result = run_aegis_command(*command, says=says)
    return result.returncode, result.stdout + result.stderr


def test_a_name_that_is_no_package_is_refused(tmp_path: Path) -> None:
    code, output = _create(tmp_path, "--yes", name="Stripe")
    assert (code, "must be lowercase" in output) == (1, True), output
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("target", "said"), [("missing", "does not exist"), (".", "already exists")]
)
def test_a_place_it_cannot_write_to_is_refused(
    tmp_path: Path, target: str, said: str
) -> None:
    (tmp_path / NAME).mkdir()
    code, output = _create(tmp_path / target, "--yes")
    assert (code, said in output) == (1, True), output
    assert list((tmp_path / NAME).iterdir()) == []


def test_what_it_is_told_is_in_the_package(tmp_path: Path) -> None:
    url = "https://github.com/someone/aegis-stack-scraper"
    code, output = _create(
        tmp_path,
        *("--author", "Demo Dev", "--description", "Reads pages"),
        *("--repository", url, "--yes"),
    )

    assert code == 0, output
    pyproject = (tmp_path / NAME / "pyproject.toml").read_text()
    for told in ("Demo Dev", "Reads pages", f'Repository = "{url}"'):
        assert told in pyproject
    # The next step is a file that is there.
    assert "Created" in output
    _, _, steps = output.partition("Next steps:")
    assert "src/aegis_stack_scraper/plugin.py" in steps
    assert (tmp_path / NAME / "src/aegis_stack_scraper/plugin.py").is_file()


def test_no_creates_nothing(tmp_path: Path) -> None:
    code, output = _create(tmp_path, says="n\n")
    assert (code, "Cancelled" in output) == (0, True), output
    assert not (tmp_path / NAME).exists()
