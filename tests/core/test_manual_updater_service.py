"""Adding a component or a service to a project, and taking it out again.

The project is its answers and little more (``make_project``), and what would
run in it is recorded (``steps``). ``tests/cli/`` runs the same commands on
generated projects.
"""

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from aegis.constants import AnswerKeys
from aegis.core import manual_updater, migration_generator
from aegis.core.component_files import get_component_files, get_template_path
from aegis.core.feature_detection import brand
from aegis.core.manual_updater import ManualUpdater
from aegis.core.migration_generator import (
    ALEMBIC_PIN,
    DATABASE_OWN,
    MigrationGenerationError,
)
from tests._files import read_tree
from tests._git import git

Project = Callable[..., Path]
Steps = list[tuple[str, ...]]

SYNC, MIGRATE = ("sync",), ("migrate",)
BASIC = {"include_auth": True, "auth_level": "basic"}
ORG_TABLES = ("auth", "auth_tokens", "auth_rbac", "auth_org")
QUEUES = "app/components/worker/queues"


def _answers(project: Path) -> dict[str, object]:
    return ManualUpdater(project).answers


@pytest.mark.parametrize(
    ("answers", "service", "options", "ran"),
    [
        # Its tables, then whatever else the new answers own tables for.
        (
            {},
            "auth",
            {},
            [
                ("migrate_gen", "auth"),
                ("migrate_gen", "auth", "auth_tokens"),
                MIGRATE,
                SYNC,
            ],
        ),
        # An upgrade: the tables of the level it goes to.
        (
            BASIC,
            "auth",
            {"auth_level": "org"},
            [
                ("migrate_gen", "auth"),
                ("migrate_gen", *ORG_TABLES, *DATABASE_OWN),
                MIGRATE,
                SYNC,
            ],
        ),
        # It keeps no tables, and an empty alembic/ fails the project's
        # revision check (#1424).
        ({}, "ai", {"ai_backend": "memory"}, [SYNC]),
        ({}, "comms", {}, [SYNC]),
        # Installed as asked, or above it: nothing to do.
        (BASIC, "auth", {"auth_level": "basic"}, []),
        ({**BASIC, "auth_level": "org"}, "auth", {"auth_level": "basic"}, []),
    ],
)
def test_what_adding_a_service_runs(
    make_project: Project,
    steps: Steps,
    answers: dict[str, object],
    service: str,
    options: dict[str, str],
    ran: Steps,
) -> None:
    project = make_project(**answers)

    result = ManualUpdater(project).add_service(service, options)

    assert steps == ran
    assert result.success is bool(ran), result.error_message
    assert (project / "alembic").exists() is (MIGRATE in ran)
    # What was asked is what is recorded, and a refusal records nothing.
    now = {**answers, **({f"include_{service}": True, **options} if ran else {})}
    assert now.items() <= _answers(project).items()


def test_a_level_turns_on_what_it_stands_for(
    make_project: Project, steps: Steps
) -> None:
    """Its templates read the flags, not the level."""
    project = make_project(**BASIC, include_auth_rbac=False, include_auth_org=False)
    ManualUpdater(project).add_service("auth", {AnswerKeys.AUTH_LEVEL: "org"})
    now = _answers(project)
    assert now[AnswerKeys.AUTH_RBAC] is now[AnswerKeys.AUTH_ORG] is True


@pytest.mark.parametrize("add", ["add_component", "add_service"])
@pytest.mark.parametrize("last", [True, False])
def test_one_of_several_adds_leaves_the_sync_to_the_last(
    make_project: Project, steps: Steps, add: str, last: bool
) -> None:
    updater = ManualUpdater(make_project())
    result = getattr(updater, add)("comms", run_post_gen=last)
    assert result.success, result.error_message
    assert steps == [SYNC] * last


@pytest.mark.usefixtures("steps")
@pytest.mark.parametrize(
    ("installed", "providers", "engine", "after"),
    [
        # A local provider chats with the engine of its name, so it moves
        # when the engine does. The cloud ones stay.
        ("ollama", "ollama,openai", "llamacpp", "llamacpp,openai"),
        (None, "openai", "ollama", "openai"),
    ],
)
def test_the_local_provider_moves_with_the_engine(
    make_project: Project,
    installed: str | None,
    providers: str,
    engine: str,
    after: str,
) -> None:
    there = {"include_inference": True, "inference_engine": installed}
    project = make_project(
        include_ai=True, ai_providers=providers, **(there if installed else {})
    )

    result = ManualUpdater(project).add_component(
        "inference", {AnswerKeys.INFERENCE_ENGINE: engine}
    )

    assert result.success, result.error_message
    now = _answers(project)
    assert now[AnswerKeys.INFERENCE_ENGINE] == engine
    assert now[AnswerKeys.AI_PROVIDERS] == after


@pytest.mark.parametrize(
    ("answers", "added", "unmerged", "named"),
    [
        # Auth and documents branch on the worker, and an add renders them
        # again. Only one with a file left as it was still has the old branch:
        # naming every one that mentions the component sent people to
        # ``aegis update`` for files that had just been written (#1279).
        (("documents", "worker"), "worker", "documents", ["documents"]),
        (("auth", "scheduler"), "scheduler", None, []),
        # Its own files were just written from the answers.
        (("worker",), "worker", "worker", []),
        # A shared file is reported on its own.
        (("redis",), "redis", "pyproject.toml", []),
    ],
)
def test_a_service_left_on_its_old_branch_is_named(
    make_project: Project,
    answers: tuple[str, ...],
    added: str,
    unmerged: str | None,
    named: list[str],
) -> None:
    installed = {AnswerKeys.include_key(name): True for name in answers}
    updater = ManualUpdater(make_project(include_database=True, **installed))
    left = [unmerged] if unmerged else []
    if unmerged in answers:
        left = get_component_files(unmerged, full=True)[:1]
    assert updater._specs_left_behind(added, left, updater.answers) == named


@pytest.mark.usefixtures("steps")
@pytest.mark.parametrize(
    ("backend", "imports"),
    [("arq", "from arq"), ("dramatiq", "import dramatiq"), ("taskiq", "taskiq")],
)
def test_a_services_queue_is_the_stacks_own_backends(
    make_project: Project,
    monkeypatch: pytest.MonkeyPatch,
    backend: str,
    imports: str,
) -> None:
    """It ships one file per backend. One is kept, under the name the worker
    looks for; the others import what the stack never installed."""
    variants = [f"{QUEUES}/meetings{x}.py" for x in ("", "_dramatiq", "_taskiq")]
    monkeypatch.setattr(
        manual_updater, "get_component_files", lambda *_, **__: variants
    )
    own = {f"{QUEUES}/system.py": "# the stack's own\n"}
    project = make_project(own, include_worker=True, worker_backend=backend)

    result = ManualUpdater(project).add_component("meetings")

    assert result.success, result.error_message
    queues = read_tree(project / QUEUES)
    assert imports in queues.pop("meetings.py")
    assert queues == {"system.py": "# the stack's own\n"}
    changed = [path for path in result.files_modified if QUEUES in path]
    assert changed == [f"{QUEUES}/meetings.py"]


class TestRemoval:
    INSTALLED = {"include_database": True, "include_meetings": True}

    @pytest.mark.parametrize("has_alembic", [True, False])
    def test_its_tables_are_exported_and_dropped(
        self, make_project: Project, steps: Steps, has_alembic: bool
    ) -> None:
        """One more revision, as for a plugin. The answers then ask for no
        alembic, but the revisions the database was built from stay: without
        the package their folder is what ``import alembic`` finds."""
        revision = {"alembic/versions/001_meetings.py": ""}
        project = make_project(revision if has_alembic else {}, **self.INSTALLED)

        result = ManualUpdater(project).remove_component("meetings")

        assert result.success, result.error_message
        dropped = [("migrate_drop", "remove_meetings"), MIGRATE]
        assert steps == [*(dropped if has_alembic else []), SYNC]
        pinned = ALEMBIC_PIN in (project / "pyproject.toml").read_text()
        assert pinned is has_alembic

    def test_it_stands_though_the_revision_cannot_be_written(
        self,
        make_project: Project,
        steps: Steps,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """Its files are already gone. The project's ``migrate_drop`` can fail
        (settings it left in ``.env``): it is said, with how to write the
        revision later."""

        def refused(*_: object) -> list[Path]:
            raise MigrationGenerationError("Settings refused AI_MODEL")

        monkeypatch.setattr(migration_generator, "_run_in_project", refused)
        project = make_project({"alembic/": ""}, **self.INSTALLED)

        result = ManualUpdater(project).remove_component("meetings")

        assert result.success, result.error_message
        assert steps == [SYNC]
        said = capsys.readouterr().out
        assert "Settings refused AI_MODEL" in said
        assert "app.cli.migrate_drop remove_meetings" in said

    @pytest.mark.usefixtures("steps")
    def test_its_settings_are_retired(
        self, make_project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The app's Settings refuse a key they do not declare, and would not
        start. Each that left ``.env.example`` is commented out in ``.env``,
        its value kept; the project's own keys are left alone."""
        env = "DATABASE_URL=mine\nRESEND_API_KEY=re_123\nRESEND_FROM=me\nMY_OWN=1\n"
        example = "DATABASE_URL=x\nRESEND_API_KEY=\n# RESEND_FROM=\n"
        project = make_project(
            {".env": env, ".env.example": example}, include_comms=True
        )

        def regenerated(
            *_: object, **__: object
        ) -> tuple[list[str], list[str], list[str]]:
            (project / ".env.example").write_text("DATABASE_URL=x\n")
            return [], [], []

        monkeypatch.setattr(ManualUpdater, "_regenerate_shared_files", regenerated)

        result = ManualUpdater(project).remove_component("comms")

        assert result.success, result.error_message
        lines = (project / ".env").read_text().splitlines()
        settings = {line for line in lines if "=" in line}
        assert settings == {
            "DATABASE_URL=mine",
            "MY_OWN=1",
            "# RESEND_API_KEY=re_123",
            "# RESEND_FROM=me",
        }
        assert any("comms" in line for line in lines if line not in settings)


def test_the_keys_an_env_example_names(make_project: Project) -> None:
    text = """
# Redis
# Where the cache and the worker's queue live
# REDIS_URL=redis://localhost:6379
DATABASE_URL=sqlite:///x?a=b
EMPTY=
"""
    assert ManualUpdater(make_project())._extract_env_vars(text) == {
        "REDIS_URL": "redis://localhost:6379",
        "DATABASE_URL": "sqlite:///x?a=b",
        "EMPTY": "",
    }


def test_what_an_installed_part_needs_is_switched_on(
    make_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``add`` reads the project as ``update`` does, and tells the user."""
    warned: list[str] = []
    monkeypatch.setattr(brand, "warn", warned.append)
    project = make_project(include_htmx=True, include_deploy=False)

    assert ManualUpdater(project).answers["include_deploy"] is True

    saved = (project / AnswerKeys.ANSWERS_FILENAME).read_text()
    assert "include_deploy: true" in saved
    [said] = warned
    assert "htmx" in said and "deploy" in said


class TestWhatTheProjectsOwnVersionHad:
    """The template at the commit the project was made from, read from git."""

    def test_a_checkout_holds_it(self, make_project: Project) -> None:
        head = git(get_template_path(), "rev-parse", "HEAD")
        paths = ManualUpdater(make_project(_commit=head))._paths_at_project_commit
        # Copier's names: no ``.jinja``, no ``{{ project_slug }}`` in front.
        assert paths is not None and {"Makefile", "app/__init__.py"} <= paths

    def test_with_no_commit_it_is_unknown(self, make_project: Project) -> None:
        assert ManualUpdater(make_project())._paths_at_project_commit is None

    @pytest.mark.parametrize("readable", [True, False])
    def test_an_installed_cli_asks_the_remote(
        self,
        make_project: Project,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
        readable: bool,
    ) -> None:
        """A wheel is no checkout: the tree is read where ``aegis update``
        looks. Offline, or for a commit the remote does not have, every
        missing file counts as deleted, and the user is told why."""
        asked = []

        def tree(commit: str, url: str) -> tuple[str, ...]:
            asked.append((commit, url))
            if not readable:
                raise subprocess.CalledProcessError(128, "git clone")
            root = "aegis/templates/copier-aegis-project/{{ project_slug }}"
            return f"{root}/Makefile", f"{root}/app/x.py.jinja", "aegis/__init__.py"

        monkeypatch.setattr(manual_updater, "template_tree_at_remote", tree)
        updater = ManualUpdater(
            make_project(_commit="abc123", _src_path="gh:owner/repo")
        )
        updater.template_path = tmp_path

        paths = updater._paths_at_project_commit

        assert asked == [("abc123", "https://github.com/owner/repo")]
        assert paths == ({"Makefile", "app/x.py"} if readable else None)
        assert ("abc123" in caplog.text) is not readable
