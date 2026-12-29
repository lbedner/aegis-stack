"""Guard: ``.copier-answers.yml`` must land INSIDE the generated project.

Copier 9.15+ writes a bare ``.copier-answers.yml`` where it was told to copy to,
which is the project's PARENT: the template keeps a project's files under
``{{ project_slug }}/``. So every render names the path (``answers_path``).
``aegis update`` reads the file at ``project_path / ANSWERS_FILENAME``, and
without it a project looks "not generated with Copier".

These run on the locked copier; ``.github/workflows/copier-canary.yml`` runs
them on the newest, which is what a fresh install gets.
"""

from __future__ import annotations

from pathlib import Path

from aegis.constants import AnswerKeys
from aegis.core.copier_manager import generate_with_copier
from aegis.core.template_cleanup import sync_template_changes
from aegis.core.template_generator import TemplateGenerator
from tests._files import write_tree
from tests._git import repo


def test_answers_file_lands_inside_project(tmp_path: Path) -> None:
    """A base stack must carry ``.copier-answers.yml`` in its own root."""
    output_dir = tmp_path / "out"
    output_dir.mkdir()

    template_gen = TemplateGenerator(
        project_name="placement_probe",
        selected_components=[],
        scheduler_backend="memory",
        selected_services=[],
    )
    generate_with_copier(template_gen, output_dir, dev_mode=True)

    found = output_dir.rglob(AnswerKeys.ANSWERS_FILENAME)
    # Under its slug, not the raw project name.
    slug = template_gen.get_template_context()["project_slug"]
    assert [path.parent for path in found] == [output_dir / slug]


def test_an_update_finds_the_answers_of_the_version_it_moves_to(
    tmp_path: Path,
) -> None:
    """A question that version added is copied into the project's answers. With
    the file out of place there is nothing to copy, and nothing says so."""
    template = repo(
        tmp_path / "template",
        {
            "copier.yml": "project_slug:\n  type: str\n",
            "{{ project_slug }}/.copier-answers.yml.jinja": (
                "project_slug: {{ project_slug }}\ninclude_new: true\n"
            ),
        },
    )
    project = tmp_path / "demo"
    write_tree(project, {AnswerKeys.ANSWERS_FILENAME: "project_slug: demo\n"})

    result = sync_template_changes(
        project, {"project_slug": "demo"}, f"git+file://{template}", "HEAD"
    )

    assert result.answers_backfilled == ["include_new"]
