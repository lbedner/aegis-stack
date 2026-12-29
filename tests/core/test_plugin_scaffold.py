"""What ``scaffold_plugin`` writes: a package that is a plugin as it stands.
What ``aegis plugins create`` refuses and passes on is in
``tests/cli/test_plugins_create_command.py``."""

import configparser
import runpy
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

from aegis import __version__
from aegis.core.plugins.scaffold import scaffold_plugin, validate_plugin_name
from aegis.core.plugins.spec import PluginKind, PluginSpec
from tests._files import read_tree

PACKAGE = "aegis_stack_metrics_hub"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    scaffold_plugin("metrics_hub", tmp_path, author="Demo Dev")
    return tmp_path / "aegis-stack-metrics_hub"


@pytest.mark.parametrize("name", ["scraper", "metrics_hub", "s3"])
def test_a_name_that_can_be_a_module_is_one(name: str) -> None:
    validate_plugin_name(name)


@pytest.mark.parametrize("name", ["Scraper", "1plugin", "a-b", "a b", "a.b", ""])
def test_any_other_name_is_refused(name: str) -> None:
    with pytest.raises(ValueError):
        validate_plugin_name(name)


def test_the_files_it_writes(root: Path) -> None:
    """``{{ project_slug }}`` stays as it is: that folder is where the
    plugin's templates are looked for."""
    assert set(read_tree(root)) == {
        "pyproject.toml",
        "README.md",
        "Makefile",
        ".gitignore",
        ".pre-commit-config.yaml",
        ".github/workflows/release.yml",
        ".github/workflows/test.yml",
        f"src/{PACKAGE}/__init__.py",
        f"src/{PACKAGE}/plugin.py",
        f"src/{PACKAGE}/templates/{{{{ project_slug }}}}"
        "/app/services/metrics_hub/__init__.py",
        "tests/__init__.py",
        "tests/test_plugin.py",
    }


def test_its_pyproject(root: Path) -> None:
    config = tomllib.loads((root / "pyproject.toml").read_text())
    project, name = config["project"], "aegis-stack-metrics_hub"
    assert project["name"] == name
    assert project["authors"] == [{"name": "Demo Dev"}]
    # The directory on aegis-stack.io finds a plugin by these.
    assert "aegis-stack-plugin" in project["keywords"]
    page = f"https://aegis-stack.io/plugins/{name}"
    # A repository not given is left out: a made-up one is someone else's.
    assert project["urls"].get("Aegis Plugin") == page
    assert "Repository" not in project["urls"]
    # It is written against this version's spec. An older one refuses a field
    # it sets, on the machine of whoever installs it.
    assert f"aegis-stack>={__version__}" in project["dependencies"]
    ours = tomllib.loads(
        Path(__file__).parents[2].joinpath("pyproject.toml").read_text()
    )
    floor = ours["project"]["requires-python"].split(",")[0]
    assert project["requires-python"].split(",")[0] == floor
    # Its template files are linted and tested in the project they land in.
    assert config["tool"]["ruff"]["extend-exclude"] == ["src/*/templates"]
    assert config["tool"]["pytest"]["ini_options"]["testpaths"] == ["tests"]


def test_its_spec_is_valid_as_written(root: Path) -> None:
    spec = runpy.run_path(str(root / f"src/{PACKAGE}/plugin.py"))["get_spec"]()
    assert isinstance(spec, PluginSpec)
    assert (spec.name, spec.kind) == ("metrics_hub", PluginKind.SERVICE)


def test_its_wheel_declares_the_plugin(root: Path, tmp_path: Path) -> None:
    """What the directory reads, and what ``aegis`` finds it by."""
    out = tmp_path / "dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(out)],
        cwd=root,
        check=True,
        capture_output=True,
    )
    [wheel] = out.glob("*.whl")
    with zipfile.ZipFile(wheel) as built:
        [name] = (n for n in built.namelist() if n.endswith("entry_points.txt"))
        entry_points = configparser.ConfigParser()
        entry_points.read_string(built.read(name).decode())
    plugins = dict(entry_points["aegis.plugins"])
    assert plugins == {"metrics_hub": f"{PACKAGE}.plugin:get_spec"}
