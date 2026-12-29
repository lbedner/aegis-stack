"""What ``.env.example`` may hold.

Post-gen copies it to ``.env``, and ``Settings`` forbids a key it does not
declare, so one meant for compose alone stops the app at import.
"""

import re
from pathlib import Path
from typing import Any

import pytest

from aegis.core.component_files import get_copier_defaults
from aegis.core.template_cleanup import _active_env_keys, removed_env_keys
from tests._files import write_tree
from tests.core._compose import render
from tests.core._templates import APP

FLAGS = [name for name, default in get_copier_defaults().items() if default is False]
# Every module with a class that ``Settings`` may inherit, of any part.
SETTINGS = [
    str(path.relative_to(APP.parent))
    for path in APP.rglob("*settings*.py*")
    if "frontend" not in str(path) and "Settings)" in path.read_text()
]


@pytest.mark.parametrize(
    "answers",
    [
        {},
        *({flag: True} for flag in FLAGS),
        dict.fromkeys(FLAGS, True),
        dict.fromkeys(FLAGS, True) | {"database_engine": "postgres"},
    ],
    ids=lambda answers: "+".join(answers) if len(answers) < 2 else str(len(answers)),
)
def test_the_app_takes_every_key_it_sets(
    tmp_path: Path, answers: dict[str, Any]
) -> None:
    config = ["app/core/config.py.jinja", *SETTINGS]
    files = {name: render(name, **answers) for name in [".env.example.jinja", *config]}
    write_tree(tmp_path, {n.removesuffix(".jinja"): t for n, t in files.items()})
    (tmp_path / ".env.example").rename(tmp_path / ".env")

    assert len(_active_env_keys(tmp_path / ".env")) > 5
    assert removed_env_keys(tmp_path) == []
    # A line appended to it (``echo X >> .env``) starts a line of its own.
    assert files[".env.example.jinja"].endswith("\n")


@pytest.mark.parametrize("name", [".env.example", ".env.deploy.example"])
def test_redis_is_named_where_the_project_has_it(name: str) -> None:
    for answers, has in (
        ({"include_redis": True}, True),
        ({"include_cache": True}, False),
    ):
        assert (
            "\nREDIS_URL=" in render(f"{name}.jinja", include_ingress=True, **answers)
        ) is has


def test_the_defaults_it_shows_are_the_apps() -> None:
    """A key left commented out says what the app does without it."""
    shown = render(".env.example.jinja", include_observability=True)
    config = render("app/core/config.py.jinja", include_observability=True)
    caps = re.findall(r"^# (OTEL_BSP_\w+)=(\d+)$", shown, re.M)
    assert caps == re.findall(r"^    (OTEL_BSP_\w+): int = (\d+)", config, re.M)
    assert len(caps) == 4
