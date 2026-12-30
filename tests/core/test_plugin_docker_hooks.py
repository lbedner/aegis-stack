"""The Dockerfile's plugin hooks: data files, not edits.

The Dockerfile is ``warn-if-diverged``: a project that ever added a build
step keeps its own, so what a plugin wrote into it would never land. It
carries two fixed hook blocks instead, and plugins contribute data:
``docker/apt-packages.txt`` (every active plugin's ``docker_packages``) and
``docker/build.d/<plugin>.sh`` (their ``docker_steps``).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tests._plugins import plugin
from tests.core._compose import render


def _apt_packages(**packages: list[str]) -> str:
    """The data file for a stack whose plugins ask for ``packages``."""
    plugins = [{"name": n, "docker_packages": p} for n, p in packages.items()]
    return render("docker/apt-packages.txt.jinja", _plugins=plugins)


def _run_layer(starts: str, tmp_path: Path) -> list[str]:
    """What the Dockerfile's ``RUN`` that ``starts`` so prints, with
    ``tmp_path`` for its root and an ``apt-get`` that prints its call."""
    layer = re.search(
        rf"^RUN ({starts}(?:.*\\\n)*.*)$", render("Dockerfile.jinja"), re.MULTILINE
    )
    assert layer is not None
    apt = tmp_path / "apt-get"
    apt.write_text('#!/bin/sh\necho "$@"\n')
    apt.chmod(0o755)
    done = subprocess.run(
        ["sh", "-c", re.sub(r"(?<= )/(?=tmp|var)", f"{tmp_path}/", layer[1])],
        env={"PATH": f"{tmp_path}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.splitlines()


@pytest.mark.parametrize(
    ("packages", "sections"),
    [
        ({"media": ["ffmpeg"]}, "\n# media\nffmpeg\n"),
        # A package two plugins need is listed once, a plugin with none not
        # at all.
        (
            {"media": ["ffmpeg", "libpq-dev"], "blog": [], "video": ["ffmpeg", "sox"]},
            "\n# media\nffmpeg\nlibpq-dev\n\n# video\nsox\n",
        ),
    ],
)
def test_each_plugins_packages_are_listed_under_its_name(
    packages: dict[str, list[str]], sections: str
) -> None:
    nothing = _apt_packages()
    assert all(line.startswith("#") for line in nothing.splitlines())
    assert _apt_packages(**packages) == f"{nothing}{sections}"


@pytest.mark.parametrize("packages", [[], ["ffmpeg", "libpq-dev"]])
def test_the_dockerfile_installs_the_packages_listed(
    tmp_path: Path, packages: list[str]
) -> None:
    (tmp_path / "tmp").mkdir()
    (tmp_path / "tmp/apt-packages.txt").write_text(_apt_packages(media=packages))

    calls = _run_layer(r"apt-get update -y && \\\n +grep", tmp_path)

    install = f"install -y --no-install-recommends {' '.join(packages)}"
    assert calls == ["update -y", *([install] if packages else []), "clean"]


def test_the_dockerfile_runs_the_build_steps_in_name_order(tmp_path: Path) -> None:
    steps = tmp_path / "tmp/build.d"
    steps.mkdir(parents=True)
    # The placeholder is always there, so the COPY has a directory.
    (steps / "README.md").write_text(render("docker/build.d/README.md.jinja"))
    for name in ("video", "media"):
        (steps / f"{name}.sh").write_text(f"echo {name}\n")

    assert _run_layer("for step", tmp_path) == ["media", "video"]


def test_the_hooks_sit_above_the_application_copy() -> None:
    """A source change must not reinstall packages or rerun steps."""
    lines = render("Dockerfile.jinja").splitlines()
    assert [line for line in lines if line.startswith("COPY")] == [
        "COPY docker/apt-packages.txt /tmp/apt-packages.txt",
        "COPY docker/build.d/ /tmp/build.d/",
        "COPY pyproject.toml uv.lock /code/",
        "COPY . /code",
    ]


@pytest.mark.parametrize(
    ("field", "name"),
    [
        *(
            ("docker_packages", name)
            for name in ("FFmpeg", "ffmpeg; rm -rf /", "-y", "ffmpeg && curl evil")
        ),
        *(("docker_steps", name) for name in ("../escape", "a b", "step.sh/../../x")),
    ],
)
def test_a_name_the_build_would_not_take_is_refused(field: str, name: str) -> None:
    """Where the plugin's author wrote it, not in the build."""
    good = {"docker_packages": ["libpq-dev", "g++"], "docker_steps": ["media"]}
    fields: dict[str, Any] = {field: [*good[field], name]}
    with pytest.raises(ValueError, match=f"{field} entry {re.escape(repr(name))}"):
        plugin("media", **fields)
