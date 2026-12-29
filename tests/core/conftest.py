"""The answers, projects and engines that files here share."""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
import yaml

from aegis.constants import AnswerKeys
from aegis.core import migration_generator, post_gen_tasks
from aegis.core.component_files import get_shared_scope, get_template_path
from aegis.core.components import COMPONENTS, ComponentType
from aegis.core.manual_updater import ManualUpdater
from aegis.core.post_gen_tasks import cleanup_components
from aegis.core.render_diff import RenderDiffEngine, build_template_env
from aegis.core.services import SERVICES
from aegis.core.template_generator import TemplateGenerator
from tests._files import read_tree, write_tree
from tests.core._compose import defaults


def make_render_diff_engine(template_root: Path, tmp_path: Path) -> RenderDiffEngine:
    """An engine over ``template_root`` with a fresh project dir under
    ``tmp_path``, using the production env semantics (build_template_env)."""
    project_path = tmp_path / "project"
    project_path.mkdir(exist_ok=True)
    return RenderDiffEngine(
        jinja_env=build_template_env(template_root),
        template_root=template_root,
        project_path=project_path,
    )


def optional_parts() -> list[str]:
    """Every component and service a project can add or remove."""
    optional = [n for n, s in COMPONENTS.items() if s.type != ComponentType.CORE]
    return [*optional, *SERVICES]


def minimal_answers(*parts: str) -> dict[str, Any]:
    """Copier's defaults, with ``parts`` on."""
    on = {AnswerKeys.include_key(name): True for name in parts}
    return {**defaults(), "project_slug": "demo", **on}


def maximal_answers(*without: str) -> dict[str, Any]:
    """Every part on but ``without``, each option at one that is not its
    default, so what is gated on one is rendered too."""
    return {
        **minimal_answers(*(n for n in optional_parts() if n not in without)),
        "database_engine": "postgres",
        "scheduler_backend": "postgres",
        "worker_backend": "arq",
        "auth_level": "org",
        "ai_backend": "sqlite",
    }


def init_answers(*components: str, services: tuple[str, ...] = ()) -> dict[str, Any]:
    """What ``aegis init`` with these answers every question."""
    chosen = TemplateGenerator("demo", [*components], selected_services=[*services])
    return chosen.get_template_context()


def left_by_init(
    root: Path, paths: Iterable[str], *components: str, services: tuple[str, ...] = ()
) -> set[str]:
    """Which of ``paths`` such a project is left with, all of them rendered."""
    write_tree(root, dict.fromkeys(paths, "# a file\n"))
    cleanup_components(root, init_answers(*components, services=services))
    return set(read_tree(root))


@pytest.fixture(scope="session")
def template_engine(tmp_path_factory: pytest.TempPathFactory) -> RenderDiffEngine:
    """An engine over the shipped tree, its project empty."""
    folder = tmp_path_factory.mktemp("template-engine")
    engine = make_render_diff_engine(get_template_path(), folder)
    # The tests render each template many times: compiled once.
    env = engine.jinja_env
    env.from_string = functools.cache(env.from_string)  # type: ignore[method-assign]
    return engine


@pytest.fixture(scope="session")
def shared_files(template_engine: RenderDiffEngine) -> list[str]:
    """The template's files that no part owns."""
    return get_shared_scope(template_engine.discover_paths())


@pytest.fixture
def conn() -> Iterator[sa.Connection]:
    """An empty database, for a revision's data statements to run on."""
    with sa.create_engine("sqlite://").begin() as connection:
        yield connection


@pytest.fixture
def make_project(tmp_path: Path) -> Callable[..., Path]:
    """A generated project, as far as ``ManualUpdater`` looks: its answers, a
    pyproject, and ``files``."""

    def make(files: dict[str, str] | None = None, **answers: object) -> Path:
        project = tmp_path / "demo-project"
        recorded = {
            "project_name": "Demo Project",
            "project_slug": "demo-project",
            "_commit": "None",
            "_src_path": "aegis/templates/copier-aegis-project",
        }
        tree = {
            AnswerKeys.ANSWERS_FILENAME: yaml.safe_dump({**recorded, **answers}),
            "pyproject.toml": '[project]\ndependencies = [\n    "fastapi",\n]\n',
        }
        write_tree(project, {**tree, **(files or {})})
        return project

    return make


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """What ``ManualUpdater`` ran in the project, in order: the revision
    generators, each with its arguments, ``migrate``, ``seed``, ``sync``.

    None of it runs: the project is no package. Nor are its shared files
    rendered again, which it does not have."""
    ran: list[tuple[str, ...]] = []

    def in_project(
        project: Path, module: str, args: list[str], **_: object
    ) -> list[Path]:
        ran.append((module.rsplit(".", 1)[-1], *args))
        versions = migration_generator.get_versions_dir(project)
        versions.mkdir(parents=True, exist_ok=True)
        revision = versions / "001_new.py"
        revision.write_text("def upgrade() -> None:\n    pass\n")
        return [revision]

    monkeypatch.setattr(migration_generator, "_run_in_project", in_project)
    monkeypatch.setattr(migration_generator, "_formatted", lambda _project, new: new)

    def done(step: str) -> Callable[..., bool]:
        def run(*_: object, **__: object) -> bool:
            ran.append((step,))
            return True

        return run

    monkeypatch.setattr(post_gen_tasks, "run_migrations", done("migrate"))
    monkeypatch.setattr(post_gen_tasks, "seed_ai_fixtures", done("seed"))
    monkeypatch.setattr(
        ManualUpdater, "run_post_generation_tasks", lambda _self: ran.append(("sync",))
    )
    monkeypatch.setattr(
        ManualUpdater, "_regenerate_shared_files", lambda *_, **__: ([], [], [])
    )
    return ran
