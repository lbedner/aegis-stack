"""``aegis remove``: components, and services, taken out of a project."""

import re
from pathlib import Path

import pytest

from aegis.core.components import COMPONENTS, CORE_COMPONENTS
from aegis.core.copier_manager import load_copier_answers
from tests._plugins import plugin

from ._project import (
    answers_only,
    changes_asked,
    dependencies_of,
    done_on,
    run_on,
)
from .conftest import ProjectFactory
from .test_utils import format_file_like_regen, run_aegis_command, strip_ansi_codes

# What stops it, before anything is deleted (the rest: test_add_command.py) -


@pytest.mark.parametrize(
    ("asked", "said"),
    [
        (["nope"], ["Unknown component: nope"]),
        (["scheduler,,database"], ["Empty component name is not allowed"]),
        (
            [],
            [
                "Error: components argument is required (or use --interactive)",
                "   Usage: aegis remove scheduler,worker",
                "   Or: aegis remove --interactive",
            ],
        ),
    ],
)
def test_a_request_that_is_refused(
    tmp_path: Path, asked: list[str], said: list[str]
) -> None:
    project = answers_only(tmp_path, include_scheduler=True)
    result = run_on(project, "remove", *asked)
    assert result.returncode == 1
    assert result.stderr.splitlines() == said
    assert load_copier_answers(project) == {"include_scheduler": True}


@pytest.mark.parametrize(
    ("component", "why"),
    [
        ("scheduler", "Not enabled: scheduler"),
        *((name, f"Cannot remove core component: {name}") for name in CORE_COMPONENTS),
    ],
)
def test_a_component_with_nothing_to_remove(
    tmp_path: Path, component: str, why: str
) -> None:
    """In a project that does not say its version, which is not gated."""
    said = done_on(answers_only(tmp_path), "remove", component)
    assert said[-2:] == [why, "No components to remove!"]


@pytest.mark.parametrize("there", [[], ["scheduler", "database"]])
def test_interactive_asks_for_what_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, there: list[str]
) -> None:
    asked: list[str] = []
    monkeypatch.setattr("typer.confirm", lambda text, **_: bool(asked.append(text)))
    project = answers_only(tmp_path, **{f"include_{name}": True for name in there})

    said = done_on(project, "remove", "--interactive")

    assert asked == [f"  Remove {COMPONENTS[n].description.lower()}?" for n in there]
    core = [f"  {name} - Core component (cannot remove)" for name in CORE_COMPONENTS]
    assert set(core if there else ["No optional components to remove"]) <= set(said)
    assert said[-1] == "No components selected for removal"


def test_help_says_that_it_deletes() -> None:
    result = run_aegis_command("remove", "--help")
    assert result.success
    shown = strip_ansi_codes(result.stdout)
    assert "Remove components from an existing Aegis Stack project." in shown
    assert "WARNING: This operation deletes files" in shown
    assert re.search(r"--force\s+-f\s", shown)


# What it takes away -------------------------------------------------------


def test_a_base_project_is_its_core_components(project_factory: ProjectFactory) -> None:
    project = project_factory("base")
    answers = load_copier_answers(project)
    assert not [
        name
        for name in COMPONENTS
        if name not in CORE_COMPONENTS and answers.get(f"include_{name}")
    ]
    for name in CORE_COMPONENTS:
        for path in COMPONENTS[name].template_files:
            assert (project / path).exists(), path


API = "app/components/backend/api"


@pytest.mark.parametrize(
    ("project_name", "asked", "off", "dependency", "files"),
    [
        (
            "base_with_scheduler",
            "scheduler",
            ["scheduler"],
            "apscheduler",
            [
                "app/components/scheduler",
                "app/entrypoints/scheduler.py",
                "tests/components/test_scheduler.py",
            ],
        ),
        (
            "scheduler_and_database",
            "scheduler,database",
            ["scheduler", "database"],
            "sqlmodel",
            ["app/entrypoints/scheduler.py", "app/core/db.py"],
        ),
        # Redis is required by the worker being removed, so it goes too.
        (
            "base_with_worker",
            "worker[arq]",
            ["worker", "redis"],
            "arq",
            [
                "app/components/worker/pools.py",
                ".claude/skills/add-background-job/SKILL.md",
            ],
        ),
        (
            "base_with_auth_service",
            "auth",
            ["auth"],
            "python-jose",
            [
                "app/services/auth/__init__.py",
                ".claude/skills/protect-an-endpoint/SKILL.md",
            ],
        ),
        # A service's option-gated files go with it, though adding it bare
        # does not write them.
        (
            "ai_with_rag_voice",
            "ai",
            ["ai"],
            "chromadb",
            [
                "app/services/rag/service.py",
                "app/cli/rag/shared.py",
                f"{API}/rag/routes.py",
                f"{API}/voice/router.py",
            ],
        ),
    ],
)
def test_what_is_removed(
    project_factory: ProjectFactory,
    project_name: str,
    asked: str,
    off: list[str],
    dependency: str,
    files: list[str],
) -> None:
    project = project_factory(project_name)
    answers = load_copier_answers(project)
    assert all(answers[f"include_{name}"] is True for name in off)
    assert dependency in dependencies_of(project)
    assert all((project / path).exists() for path in files)

    done_on(project, "remove", asked)

    answers = load_copier_answers(project)
    assert [answers[f"include_{name}"] for name in off] == [False] * len(off)
    assert dependency not in dependencies_of(project)
    assert not [path for path in files if (project / path).exists()]


def test_the_makefile_does_not_name_the_compose_file_ingress_took_with_it(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory(components=("ingress",))
    makefile, compose = project / "Makefile", project / "docker-compose.prod.yml"
    assert compose.name in makefile.read_text()

    done_on(project, "remove", "ingress")

    assert not compose.exists()
    assert compose.name not in makefile.read_text()


@pytest.mark.slow
def test_the_scheduler_warning_says_what_goes(
    project_factory: ProjectFactory,
) -> None:
    project = project_factory("base_with_scheduler_sqlite")
    said = "\n".join(done_on(project, "remove", "scheduler"))
    assert "scheduler.db" not in said
    assert "exported to plugin-exports under the storage folder, then dropped" in said


@pytest.mark.slow
def test_a_component_comes_and_goes(project_factory: ProjectFactory) -> None:
    project = project_factory("base_with_scheduler")
    entrypoint = project / "app/entrypoints/scheduler.py"
    for command, there in (("remove", False), ("add", True), ("remove", False)):
        done_on(project, command, "scheduler")
        assert entrypoint.exists() is there
        assert load_copier_answers(project)["include_scheduler"] is there


@pytest.mark.slow
def test_removing_one_leaves_the_others(project_factory: ProjectFactory) -> None:
    """Down to the core, one at a time."""
    left = {
        "scheduler": "app/entrypoints/scheduler.py",
        "worker": "app/components/worker/pools.py",
        "database": "app/core/db.py",
    }
    project = project_factory(components=list(left))
    for name, path in list(left.items()):
        done_on(project, "remove", name)

        del left[name]
        assert not (project / path).exists()
        answers = load_copier_answers(project)
        assert answers[f"include_{name}"] is False
        for other, kept in left.items():
            assert answers[f"include_{other}"] is True
            assert (project / kept).exists(), kept
    for name in CORE_COMPONENTS:
        for path in COMPONENTS[name].template_files:
            assert (project / path).exists(), path


@pytest.mark.slow
def test_htmx_is_undone_whole(project_factory: ProjectFactory) -> None:
    """The frontend spans a component tree, shared-file gates and node build
    files. The mount is in a shared file: left behind, main.py imports what
    is gone and the app dies at startup. Flet is core, and not touched.

    ``before`` is put through the regen's own format, as init's ``make fix``
    can fail under load.
    """
    project = project_factory("base_htmx")
    flet_main = project / "app/components/frontend/main.py"
    format_file_like_regen(flet_main, project)
    before = flet_main.read_text()
    mounts = project / "app/integrations/main.py"
    own = ("app/components/web_frontend", "package.json", "tailwind.config.js")
    assert all((project / path).exists() for path in own)
    assert "web_frontend" in mounts.read_text()

    done_on(project, "remove", "htmx")

    assert not [path for path in own if (project / path).exists()]
    assert load_copier_answers(project)["include_htmx"] is False
    assert "web_frontend" not in mounts.read_text()
    assert "app.mount(DASHBOARD_PATH, " in mounts.read_text()
    assert "jinja2" not in (project / "pyproject.toml").read_text().lower()
    assert flet_main.read_text() == before


# What an installed part requires ------------------------------------------


@pytest.fixture
def auth_required_by_a_plugin(
    project_factory: ProjectFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """An auth project with an installed plugin ``dash`` that requires auth."""
    project = project_factory("base_with_auth_service")
    answers_file = project / ".copier-answers.yml"
    answers_file.write_text(answers_file.read_text() + "include_dash: true\n")
    dash = plugin("dash", required_services=["auth"])
    monkeypatch.setattr("aegis.commands.remove.discover_plugins", lambda: [dash])
    return project


@pytest.mark.parametrize(
    ("command", "part", "needs_it"),
    [
        ("remove", "database", "auth"),
        ("remove", "auth", "dash"),
        ("remove-service", "auth", "dash"),
    ],
)
def test_a_part_another_requires_is_refused(
    auth_required_by_a_plugin: Path, command: str, part: str, needs_it: str
) -> None:
    project = auth_required_by_a_plugin

    result = run_on(project, command, part)

    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        f"Cannot remove {part!r}: still required by {needs_it!r}",
        "   Remove dependents first, or pass --force to override.",
    ]
    assert load_copier_answers(project)[f"include_{part}"] is True
    assert (project / "app/core/db.py").exists()


@pytest.mark.parametrize(
    ("command", "part", "needs_it"),
    [("remove", "database", "auth"), ("remove-service", "auth", "dash")],
)
def test_force_removes_it_with_a_warning(
    auth_required_by_a_plugin: Path,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    part: str,
    needs_it: str,
) -> None:
    removed = changes_asked(monkeypatch)

    said = done_on(auth_required_by_a_plugin, command, part, "--force")

    assert f"Forcing removal of {part!r}, still required by {needs_it!r}" in said
    assert removed == [(part, {})]
