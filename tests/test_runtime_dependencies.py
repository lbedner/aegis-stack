"""Guards on [project].dependencies — what an installed aegis-stack can rely on.

Dev extras exist only in this repo's venv. Anything the CLI shells out to at
RUNTIME (uvx / pip installs, no extras) must be a runtime dependency, or the
feature silently degrades in production while every local test passes.
"""

import tomllib
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.utils import parse_wheel_filename

from aegis.config.defaults import SUPPORTED_PYTHON_VERSIONS

ROOT = Path(__file__).parent.parent
PYPROJECT = ROOT / "pyproject.toml"


def _runtime_dependencies() -> list[str]:
    with PYPROJECT.open("rb") as handle:
        return tomllib.load(handle)["project"]["dependencies"]


def test_ruff_is_a_runtime_dependency() -> None:
    """The updater's 3-way merges shell out to ruff at runtime.

    ``template_cleanup.run_ruff_on_text`` (used by both the version-update
    sync and the ManualUpdater add/remove path, issue #715) needs a ruff
    binary in the installed environment. When it is only a dev extra, a
    uvx-installed CLI finds no ruff, every Python merge degrades to the raw
    byte-level path, and pristine projects get spurious update conflicts —
    exactly what the 0.9.0 -> 0.9.1rc3 TestPyPI upgrade test caught.
    """
    assert any(Requirement(dep).name == "ruff" for dep in _runtime_dependencies()), (
        "ruff must be declared in [project].dependencies, not only the dev "
        "extra: aegis update / add-service merge correctness depends on it"
    )


def _has_wheel(package: dict[str, Any], python: str) -> bool:
    """Whether any of the package's wheels runs on this CPython ("3.14")."""
    minor = python.replace(".", "")
    return any(
        tag.abi == "abi3"
        or (
            tag.interpreter in ("py3", f"py{minor}", f"cp{minor}")
            and tag.abi in ("none", f"cp{minor}")
        )
        for wheel in package["wheels"]
        for tag in parse_wheel_filename(wheel["url"].rsplit("/", 1)[-1])[3]
    )


def test_the_lock_installs_on_every_supported_python_without_a_compiler() -> None:
    """A clone's first command is ``make install``, on the newest Python uv finds.

    The lock held a pydantic-core with no 3.14 wheel, so uv built it from
    source and the install failed.
    """
    with (ROOT / "uv.lock").open("rb") as handle:
        packages = [p for p in tomllib.load(handle)["package"] if p.get("wheels")]

    missing = [
        f"{package['name']} {package['version']} on {python}"
        for python in SUPPORTED_PYTHON_VERSIONS
        for package in packages
        if not _has_wheel(package, python)
    ]
    assert not missing, f"uv lock --upgrade-package these: {missing}"
