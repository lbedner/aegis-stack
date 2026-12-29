"""An add or a remove meets a file the user has edited (issue #715).

The template's change is merged into it, or marked as a conflict where both
changed the same lines, or the file is left alone and named. The merge itself:
``core/test_render_diff_merge_failure.py``.
"""

import re
from pathlib import Path

import pytest

from tests.cli._project import regenerate
from tests.cli.conftest import ProjectFactory

# Each merge starts ruff and git several times. Beside the tests that generate
# whole stacks, those starts fail for want of processes and the merge is given
# up: with them in one group, they run one after another.
pytestmark = pytest.mark.xdist_group("generated_stacks")

CONFIG = "app/core/config.py"
COMPOSE = "docker-compose.yml"
DOCKERFILE = "Dockerfile"


def _edit(path: Path, added: str) -> str:
    path.write_text(path.read_text().rstrip("\n") + "\n" + added)
    return path.read_text()


@pytest.mark.parametrize(
    ("stack", "file", "edit", "change", "text", "there_after"),
    [
        ("base", CONFIG, "\nMINE = 'keep'\n", "database", "DATABASE_URL", True),
        (
            "base_with_database",
            CONFIG,
            "\nMINE = 'keep'\n",
            "database",
            "DATABASE_URL",
            False,
        ),
        ("base", COMPOSE, "  mine:\n    image: mine:1\n", "redis", "  redis:", True),
    ],
)
def test_the_change_is_merged_around_an_edit_elsewhere(
    project_factory: ProjectFactory,
    stack: str,
    file: str,
    edit: str,
    change: str,
    text: str,
    there_after: bool,
) -> None:
    project = project_factory(stack)
    before = _edit(project / file, edit)
    assert (text in before) is not there_after

    written, by_hand = regenerate(project, **{f"include_{change}": there_after})

    after = (project / file).read_text()
    assert edit.strip().split("\n")[0].split(" =")[0] in after
    assert (text in after) is there_after
    assert "<<<<<<<" not in after
    assert file in written
    assert file not in by_hand


def test_an_edit_to_the_same_line_is_marked_with_both_sides(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_database")
    config = project / CONFIG
    theirs = 'DATABASE_URL: str = "sqlite:///./data/app.db"'
    assert theirs in config.read_text()
    config.write_text(config.read_text().replace("data/app.db", "data/mine.db"))

    written, by_hand = regenerate(project, database_engine="postgres")

    _, _, conflict = config.read_text().partition("<<<<<<<")
    mine, _, template = conflict.partition("=======")
    template, _, _ = template.partition(">>>>>>>")
    assert ("mine.db" in mine, "postgresql://" in template) == (True, True)
    assert CONFIG in by_hand
    assert CONFIG not in written


@pytest.mark.parametrize(
    ("file", "edit", "change"),
    [
        # Not Python that ruff can read, so there is nothing safe to merge.
        (CONFIG, "\ndef this_is( # unfinished\n", "database"),
        # Never merged: a build step the template does not know of could end
        # up in the wrong stage (its ``warn-if-diverged`` line).
        (DOCKERFILE, "\nRUN mine\n", "htmx"),
    ],
)
def test_a_file_that_is_not_merged_is_left_as_it_is_and_named(
    project_factory: ProjectFactory, file: str, edit: str, change: str
) -> None:
    project = project_factory("base")
    before = _edit(project / file, edit)

    written, by_hand = regenerate(project, **{f"include_{change}": True})

    assert (project / file).read_text() == before
    assert file in by_hand
    assert file not in written


@pytest.mark.parametrize(("stack", "htmx"), [("base", True), ("base_htmx", False)])
def test_an_unedited_dockerfile_follows_htmx(
    project_factory: ProjectFactory, stack: str, htmx: bool
) -> None:
    """Left behind, its CSS stage copies a ``package.json`` that is gone and
    the image does not build (issue #870)."""
    project = project_factory(stack)
    dockerfile = project / DOCKERFILE
    assert ("css-build" in dockerfile.read_text()) is not htmx

    written, by_hand = regenerate(project, include_htmx=htmx)

    assert ("css-build" in dockerfile.read_text()) is htmx
    assert DOCKERFILE in written
    assert DOCKERFILE not in by_hand


def test_a_file_that_was_only_formatted_is_not_an_edited_one(
    project_factory: ProjectFactory,
) -> None:
    """A ``make fix`` can leave it with other quotes, breaks and import order
    than the template's own."""
    project = project_factory("base")
    config = project / CONFIG
    rendered = config.read_text()
    config.write_text(re.sub(r'= "(\w+)"\n', r"= '\1'\n", rendered))
    assert config.read_text() != rendered

    written, by_hand = regenerate(project, include_redis=True)

    assert CONFIG in written
    assert CONFIG not in by_hand
    assert "= '" not in config.read_text()  # written over, not merged into
