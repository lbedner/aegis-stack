"""``aegis update``: what it refuses, what it shows, the steps it takes and
in what order, and what it records of where it left the project."""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from aegis.commands import update as upd
from aegis.config.defaults import version_to_git_tag
from aegis.constants import AnswerKeys
from aegis.core.component_files import TEMPLATE_PROJECT_TREE
from aegis.core.copier_manager import load_copier_answers
from aegis.core.copier_updater import (
    resolve_ref_to_commit,
    resolve_ref_to_commit_remote,
)
from aegis.core.template_cleanup import SyncResult
from aegis.core.version_compatibility import get_cli_version
from tests._files import write_tree
from tests._git import git, repo

from .test_utils import run_aegis_command, strip_ansi_codes

if TYPE_CHECKING:
    from tests.cli.conftest import ProjectFactory

ANSWERS = AnswerKeys.ANSWERS_FILENAME
PENDING = ".git/aegis-update-pending.json"
OLD, NEW = "a" * 40, "f" * 40
BACKUP = "aegis-backup-123"
HELD = {
    "_commit": OLD,
    "_src_path": "gh:lbedner/aegis-stack",
    "_template_version": "0.11.1",
    "project_slug": "demo",
}
AGENT = "image: app-deploy-agent:{}\n"
CONFLICTED = "<<<<<<< ours\nserve:\n=======\nrun:\n>>>>>>> theirs\n"


def _update(project: Path, *args: str) -> tuple[int, str, str]:
    """Its exit code, and what it printed to stdout and to stderr."""
    result = run_aegis_command("update", "--project-path", str(project), *args)
    out, err = strip_ansi_codes(result.stdout), strip_ansi_codes(result.stderr)
    return result.returncode, out, err


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """What an update reads of a project: its answers, in a repository."""
    return repo((tmp_path / "app").resolve(), {ANSWERS: yaml.safe_dump(HELD)})


@pytest.fixture
def template(tmp_path: Path) -> Path:
    """A template checkout one commit past its release."""
    checkout = repo((tmp_path / "template").resolve(), {"copier.yml": "{}\n"})
    git(checkout, "tag", "-a", "v0.11.1", "-m", "release")
    git(checkout, "tag", "light")
    git(checkout, "commit", "-q", "--allow-empty", "-m", "after the tag")
    return checkout


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """The steps an update hands to others, recorded in order, each done
    well. Every ref is ``NEW``, whatever history this checkout holds (CI's
    has no tags)."""
    steps = MagicMock()
    steps.resolve_ref_to_commit.return_value = NEW
    steps.resolve_ref_to_commit_remote.return_value = None
    steps.create_backup_point.return_value = BACKUP
    steps.sync_template_changes.return_value = SyncResult()
    steps.generate_missing_migrations.return_value = []
    steps.run_post_generation_tasks.return_value = True
    steps.rollback_to_backup.return_value = (True, "Rolled back")
    for name in (
        "resolve_ref_to_commit",
        "resolve_ref_to_commit_remote",
        "create_backup_point",
        "sync_template_changes",
        "generate_missing_migrations",
        "run_post_generation_tasks",
        "rollback_to_backup",
        "cleanup_backup_tag",
    ):
        monkeypatch.setattr(upd, name, getattr(steps, name))
    monkeypatch.setattr("copier.run_update", steps.run_update)
    return steps


def _taken(steps: MagicMock) -> list[str]:
    """The steps taken, in order; naming a commit changes nothing."""
    return [call[0] for call in steps.mock_calls if "resolve" not in call[0]]


def test_help_names_the_options() -> None:
    result = run_aegis_command("update", "--help")
    assert result.success
    shown = set(re.findall(r"--[a-z-]+", strip_ansi_codes(result.stdout)))
    assert {
        "--to-version",
        "--dry-run",
        "--template-path",
        "--yes",
        "--finish",
    } <= shown


@pytest.mark.parametrize("files", [None, {}, {"pyproject.toml": "[project]\n"}])
def test_a_project_copier_did_not_make_is_refused(
    tmp_path: Path, files: dict[str, str] | None
) -> None:
    where = (tmp_path / "old").resolve()
    if files is not None:
        write_tree(where, files)
    code, _, err = _update(where)
    assert code == 1
    assert err == (
        f"Project at {where} was not generated with Copier.\n"
        "   The 'aegis update' command only works with Copier-generated projects.\n"
        "   Projects generated before v0.2.0 need to be regenerated.\n"
    )


def test_uncommitted_changes_are_refused(project: Path, steps: MagicMock) -> None:
    (project / "dirty.txt").write_text("not committed")
    code, _, err = _update(project, "--yes")
    assert code == 1
    assert err == (
        "Git tree has uncommitted changes\n"
        "   Commit or stash your changes before running 'aegis update'.\n"
        "   Copier requires a clean git tree to safely merge changes.\n"
    )
    assert steps.mock_calls == []


def test_a_generated_project_is_previewed_and_left_alone(
    project_factory: "ProjectFactory",
) -> None:
    """The real sync, on a real project: one made from a working tree, with
    no commit to compare."""
    project = project_factory("base")
    code, out, _ = _update(project, "--to-version", "HEAD", "--dry-run")
    assert code == 0
    assert "Git tree is clean\nWarning: Cannot determine current template" in out
    assert "What this would do to your files:\n" in out
    assert "DRY RUN MODE - No changes will be applied\n" in out
    assert git(project, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    ("ref", "target", "said"),
    [
        ("HEAD", NEW, "DRY RUN MODE"),
        ("HEAD", OLD, "Project is already at the target commit"),
        # Only a release can be compared by its name: a branch moves.
        ("v-next", NEW, "DRY RUN MODE"),
        ("0.7.0-rc1", NEW, "Project is already at the requested version"),
    ],
)
def test_a_ref_that_moves_is_compared_by_its_commit(
    project: Path, steps: MagicMock, ref: str, target: str, said: str
) -> None:
    repo(project, {ANSWERS: yaml.safe_dump(HELD | {"_template_version": ref})})
    steps.resolve_ref_to_commit.return_value = target
    code, out, _ = _update(project, "--to-version", ref, "--dry-run")
    assert code == 0
    assert said in out


@pytest.mark.parametrize("dry_run", [True, False])
@pytest.mark.parametrize(
    ("ref", "target"), [("HEAD", OLD), (HELD["_template_version"], NEW)]
)
def test_a_version_left_behind_is_put_right_when_already_up_to_date(
    project: Path, steps: MagicMock, ref: str, target: str, dry_run: bool
) -> None:
    """An earlier update never moved the deploy agent's: nothing to merge is
    no reason to leave it."""
    repo(project, {"docker-compose.dev.yml": AGENT.format("0.14.0")})
    steps.resolve_ref_to_commit.return_value = target
    flags = ["--dry-run"] if dry_run else []
    assert _update(project, "--to-version", ref, *flags)[0] == 0
    version = "0.14.0" if dry_run else upd.aegis_version
    pinned = (project / "docker-compose.dev.yml").read_text()
    assert pinned == AGENT.format(version)


@pytest.mark.parametrize(
    ("args", "code", "said"),
    [
        # Unasked, the target is the CLI's own version: a checkout ahead of
        # that tag is up to date.
        ([], 0, "Project is newer than the target template version\n"),
        (["--to-version", "0.9.0"], 1, "Downgrade not supported\n"),
    ],
)
def test_a_project_ahead_of_its_target_is_left_there(
    project: Path, steps: MagicMock, args: list[str], code: int, said: str
) -> None:
    with patch.object(upd, "is_version_downgrade", return_value=True):
        ended, out, err = _update(project, "--yes", *args)
    assert ended == code
    assert said in (err if code else out)
    assert ("Downgrade" in out + err) is bool(code)
    assert "create_backup_point" not in _taken(steps)


@pytest.mark.parametrize(
    ("asked", "ref", "shown"),
    [
        (
            None,
            version_to_git_tag(get_cli_version()),
            f"{get_cli_version()} (current CLI)",
        ),
        ("0.1.5", "v0.1.5", "0.1.5"),
        # A preview of one that is not there has no changelog, and ends well.
        ("999.999.999", "v999.999.999", "999.999.999"),
    ],
)
def test_the_version_updated_to(
    project: Path, steps: MagicMock, asked: str | None, ref: str, shown: str
) -> None:
    args = ["--to-version", asked] if asked else []
    code, out, _ = _update(project, "--dry-run", *args)
    assert code == 0
    assert (
        f"   Current CLI:      {get_cli_version()}\n"
        f"   Current Template: {HELD['_template_version']}\n"
        f"   Target Template:  {shown}\n"
    ) in out
    assert steps.sync_template_changes.call_args.args[3] == ref


def test_the_changelog_is_shown(project: Path, steps: MagicMock) -> None:
    changes = "New Features:\n  Added AI service"
    with patch.object(upd, "get_changelog", return_value=changes) as changelog:
        _, out, _ = _update(project, "--to-version", "HEAD", "--dry-run")
    rule = "-" * 50
    assert f"Changelog:\n{rule}\n{changes}\n{rule}\n" in out
    assert changelog.call_args.args[:2] == (OLD, "HEAD")


def test_a_dry_run_names_what_would_change_and_changes_nothing(
    project: Path, steps: MagicMock
) -> None:
    """It runs the real sync, on a copy (#774)."""

    def sync(target: Path, *_: Any, **__: Any) -> SyncResult:
        (target / ANSWERS).write_text("changed")
        return SyncResult(synced=["Makefile", "app/a.py"], conflicts=["pyproject.toml"])

    steps.sync_template_changes.side_effect = sync
    code, out, _ = _update(project, "--dry-run")
    assert code == 0
    assert (
        "   2 file(s) would be updated\n"
        "   1 file(s) would need manual resolution:\n"
        "      - pyproject.toml\n"
    ) in out
    assert load_copier_answers(project) == HELD
    assert "create_backup_point" not in _taken(steps)


def test_a_preview_that_fails_does_not_fail_the_dry_run(
    project: Path, steps: MagicMock
) -> None:
    steps.sync_template_changes.side_effect = RuntimeError("render exploded")
    code, out, err = _update(project, "--dry-run")
    assert code == 0
    assert "Could not preview file changes: render exploded" in out + err


def test_a_dry_run_previews_the_answers_the_update_will_use(
    project: Path, steps: MagicMock
) -> None:
    """What the project is seen to have fills only what it never answered."""
    repo(project, {ANSWERS: yaml.safe_dump(HELD | {"include_auth": False})})
    seen = {"a_newer_question": True, "include_auth": True}
    with patch(
        "aegis.core.feature_detection.detect_existing_features", return_value=seen
    ):
        assert _update(project, "--dry-run")[0] == 0
    answers = steps.sync_template_changes.call_args.args[1]
    assert answers == HELD | {"include_auth": False, "a_newer_question": True}


def test_an_update_switches_on_what_htmx_requires(
    steps: MagicMock, project_factory: "ProjectFactory"
) -> None:
    """``include_deploy: false`` was written before htmx required deploy."""
    project = project_factory("base_htmx")
    text = (project / ANSWERS).read_text()
    old = text.replace("include_deploy: true", "include_deploy: false")
    assert old != text
    repo(project, {ANSWERS: old})
    code, out, err = _update(project, "--dry-run")
    assert code == 0
    assert steps.sync_template_changes.call_args.args[1]["include_deploy"] is True
    assert "htmx requires deploy: turning deploy on" in out + err


def test_an_update_goes_ahead_only_when_told_to(
    project: Path, steps: MagicMock
) -> None:
    with patch("typer.confirm", return_value=False) as confirm:
        code, out, _ = _update(project)
    confirm.assert_called_once_with("Apply this update?", default=True)
    assert code == 0
    assert "Update cancelled" in out
    assert "create_backup_point" not in _taken(steps)


def test_the_steps_of_an_update(project: Path, steps: MagicMock) -> None:
    """The migrations a project predates are written before post-generation
    upgrades its database, or it is stamped past them (#1024)."""
    repo(project, {ANSWERS: yaml.safe_dump(HELD | {"include_auth": True})})
    code, out, _ = _update(project, "--to-version", "HEAD", "--yes")
    assert code == 0
    assert "Update completed successfully!" in out
    assert _taken(steps) == [
        "create_backup_point",
        "run_update",
        "sync_template_changes",
        "generate_missing_migrations",
        "run_post_generation_tasks",
        "cleanup_backup_tag",
    ]
    assert steps.generate_missing_migrations.call_args.args[0] == project
    steps.cleanup_backup_tag.assert_called_once_with(project, BACKUP)
    assert load_copier_answers(project)["_commit"] == NEW


def test_a_target_that_names_no_commit_is_refused(
    project: Path, steps: MagicMock
) -> None:
    """Before anything changes: where it left the project would be unknown."""
    steps.resolve_ref_to_commit.return_value = None
    code, _, err = _update(project, "--to-version", "33d6b105", "--yes")
    assert code == 1
    assert "Cannot resolve 33d6b105 to a commit" in err
    assert _taken(steps) == []
    assert load_copier_answers(project) == HELD


def test_a_setup_task_that_failed_is_said(project: Path, steps: MagicMock) -> None:
    steps.run_post_generation_tasks.return_value = False
    code, out, err = _update(project, "--yes")
    assert code == 0
    assert "Update completed with some post-generation task failures" in out + err
    assert "completed successfully" not in out + err
    steps.cleanup_backup_tag.assert_not_called()


def test_an_update_that_fails_is_rolled_back(project: Path, steps: MagicMock) -> None:
    steps.run_update.side_effect = RuntimeError("Copier failed")
    code, out, err = _update(project, "--yes")
    assert code == 1
    assert "Update failed: Copier failed" in err
    assert "Rolled back" in out
    steps.rollback_to_backup.assert_called_once_with(project, BACKUP)


def test_an_update_says_what_to_know_before_deploying(
    steps: MagicMock, project_factory: "ProjectFactory"
) -> None:
    """A project that crossed 0.6.12 came back behind a sign-in, and crashed
    at boot on a key its Settings had dropped: both are known here (#1020,
    #1029), as is an image tag shared with every other project (#1027)."""
    project = project_factory("base_with_auth_service")
    env = "DOCS_AUTH_ENABLED=true\nAPP_ENV=dev\nAEGIS_STACK_TAG=aegis-stack:latest\n"
    held = load_copier_answers(project) | {"_template_version": "0.6.11"}
    repo(project, {".env": env, ANSWERS: yaml.safe_dump(held)})

    _, out, _ = _update(project, "--yes")

    lines = [line.strip() for line in out.splitlines()]
    assert [line for line in lines if line.startswith(".env ")] == [
        ".env sets DOCS_AUTH_ENABLED, which Settings no longer declares (boot would"
        " fail): set DOCS_USERNAME and DOCS_PASSWORD instead",
        ".env keeps the old default for AEGIS_STACK_TAG: shared with every other"
        " Aegis project on this machine; set"
        f" AEGIS_STACK_TAG={held['project_slug']}:latest",
    ]
    assert any(line.startswith("Since 0.6.12: The Flet dashboard") for line in lines)
    assert "To keep the previous behavior: AUTH_ENABLED=false in .env" in out
    # Credentials: reported on, never written.
    assert (project / ".env").read_text() == env


def test_an_update_stopped_on_conflicts_is_finished_later(
    project: Path, steps: MagicMock
) -> None:
    """Post-generation would fail on the markers and roll the merge back, so
    it waits, with the backup kept; and the files are named (#1016, #1018)."""

    def sync(target: Path, *_: Any, **__: Any) -> SyncResult:
        (target / "Makefile").write_text(CONFLICTED)
        return SyncResult(conflicts=["Makefile"])

    repo(project, {"docker-compose.dev.yml": AGENT.format("0.14.0")})
    steps.sync_template_changes.side_effect = sync
    code, out, _ = _update(project, "--to-version", "v0.12.0", "--yes")
    assert code == 0
    assert "      - Makefile\n" in out
    assert "Skipping post-generation tasks" in out
    assert "After resolving conflicts: aegis update --finish" in out
    assert f"Backup tag preserved: {BACKUP}" in out
    assert load_copier_answers(project) == HELD
    # Pinned to a commit while it can be resolved (#1353).
    assert json.loads((project / PENDING).read_text())["target_commit"] == NEW
    steps.resolve_ref_to_commit.return_value = None

    # Not while a marker is left.
    code, out, _ = _update(project, "--finish")
    assert code == 1
    assert "1 file(s) still contain conflicts" in out
    assert "      - Makefile\n" in out
    steps.run_post_generation_tasks.assert_not_called()
    steps.cleanup_backup_tag.assert_not_called()

    (project / "Makefile").write_text("serve:\n")
    code, out, _ = _update(project, "--finish")
    assert code == 0
    assert "Update finished!" in out
    assert steps.run_post_generation_tasks.call_args.kwargs["relock"] is True
    steps.cleanup_backup_tag.assert_called_once_with(project, BACKUP)
    assert load_copier_answers(project) == HELD | {
        "_commit": NEW,
        "_template_version": "0.12.0",
    }
    pinned = (project / "docker-compose.dev.yml").read_text()
    assert pinned == AGENT.format(upd.aegis_version)
    assert not (project / PENDING).exists()


def test_there_is_nothing_to_finish_without_one(project: Path) -> None:
    code, out, _ = _update(project, "--finish")
    assert code == 1
    assert "No conflicted update pending - nothing to finish" in out


@pytest.mark.parametrize(
    ("args", "code", "said"),
    [
        (["--dry-run"], 0, "An update to v0.11.1 is pending, stopped on conflicts."),
        (
            ["--to-version", "HEAD", "--yes"],
            1,
            "An update to v0.11.1 is already pending; you asked for HEAD.",
        ),
        # A record from before the commit was kept in it (#1353).
        (["--finish"], 1, "Cannot resolve v0.11.1 to a commit"),
    ],
)
def test_a_pending_update_that_cannot_go_on_is_left_as_it_was(
    project: Path, steps: MagicMock, args: list[str], code: int, said: str
) -> None:
    """Its flags were dropped: a dry run finished it, and deleted its backup
    (#1132)."""
    steps.resolve_ref_to_commit.return_value = None
    record = {
        "target_ref": "v0.11.1",
        "template_root": str(project),
        "backup_tag": BACKUP,
    }
    (project / PENDING).write_text(json.dumps(record))
    ended, out, _ = _update(project, *args)
    assert ended == code
    assert said in out
    assert _taken(steps) == []
    assert upd.load_pending(project) == record
    assert load_copier_answers(project) == HELD


def test_a_pending_update_is_kept_in_a_linked_worktree(
    tmp_path: Path, project: Path
) -> None:
    """Its ``.git`` is a file that points at one."""
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-qb", "linked", str(linked))
    upd._record_pending_update(
        linked,
        target_ref="v0.13.0",
        template_root=project,
        backup_tag=BACKUP,
        target_commit=NEW,
        installed=frozenset({"fastapi"}),
    )
    assert upd.load_pending(linked) == {
        "target_ref": "v0.13.0",
        "template_root": str(project),
        "backup_tag": BACKUP,
        "target_commit": NEW,
        "installed": ["fastapi"],
    }


@pytest.mark.parametrize(
    ("path", "problem"),
    [
        ("{tmp}/gone", "Template path does not exist: {path}"),
        ("~/no-such-aegis-stack", "Template path does not exist: {path}"),
        ("{tmp}/empty", "Invalid template: missing copier.yml at {path}"),
        ("{tmp}/plain", "Template path must be a git repository: {path}"),
    ],
)
def test_a_template_path_that_is_no_template_is_refused(
    project: Path, tmp_path: Path, path: str, problem: str
) -> None:
    (tmp_path / "empty").mkdir()
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain/copier.yml").write_text("{}\n")
    path = path.format(tmp=tmp_path)
    code, _, err = _update(project, "--template-path", path, "--dry-run")
    assert code == 1
    assert err == problem.format(path=Path(path).expanduser().resolve()) + "\n"


@pytest.mark.parametrize(
    ("flag", "used"), [(None, "/env/path"), ("/flag/path", "/flag/path")]
)
def test_the_flag_wins_over_the_variable(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    flag: str | None,
    used: str,
) -> None:
    monkeypatch.setenv("AEGIS_TEMPLATE_PATH", "/env/path")
    code, _, err = _update(project, *(["--template-path", flag] if flag else []))
    assert (code, err) == (1, f"Template path does not exist: {used}\n")


def test_copier_leaves_the_answers_to_us(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real Copier update. Every release's template records the checkout
    Copier read it from as ``_src_path``, a folder gone by the next step."""
    monkeypatch.setattr(upd, "run_post_generation_tasks", lambda *_, **__: True)
    recorded = "_src_path: {{ _copier_conf.src_path }}\nproject_slug: demo\n"
    tree = Path(TEMPLATE_PROJECT_TREE)
    files = {
        "copier.yml": f"_subdirectory: {tree.parent}\nproject_slug:\n  type: str\n",
        f"{tree}/.copier-answers.yml.jinja": recorded,
        f"{tree}/app.txt": "one\n",
    }
    template = repo((tmp_path / "template").resolve(), files)
    git(template, "tag", "v0.1.0")
    held = {
        **HELD,
        "_commit": git(template, "rev-parse", "HEAD"),
        "_src_path": f"git+file://{template}",
    }
    generated = {ANSWERS: yaml.safe_dump(held), "app.txt": "one\n"}
    project = repo((tmp_path / "demo").resolve(), generated)
    (template / tree / "app.txt").write_text("two\n")
    git(template, "commit", "-qam", "two")

    where = ["--template-path", str(template), "--to-version", "HEAD"]
    code, _, err = _update(project, *where, "--yes")

    assert code == 0, err
    assert (project / "app.txt").read_text() == "two\n"
    answers = load_copier_answers(project)
    assert answers["_src_path"] == held["_src_path"]
    assert answers["_commit"] == git(template, "rev-parse", "HEAD")
    assert answers.keys() == held.keys()


@pytest.mark.parametrize(
    ("given", "source"),
    [("flag", "flag"), ("variable", "AEGIS_TEMPLATE_PATH"), ("empty variable", None)],
)
def test_where_the_template_came_from_is_said(
    project: Path,
    template: Path,
    steps: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    given: str,
    source: str | None,
) -> None:
    held = {"variable": str(template), "empty variable": ""}
    monkeypatch.setenv("AEGIS_TEMPLATE_PATH", held.get(given, ""))
    flags = ["--template-path", str(template)] if given == "flag" else []
    code, out, _ = _update(project, "--to-version", "HEAD", "--dry-run", *flags)
    assert code == 0
    said = [line for line in out.splitlines() if "custom template" in line]
    line = f"Using custom template ({source}): {template}"
    assert said == ([line] if source else [])


def test_a_template_of_this_machine_alone_is_said(
    project: Path, template: Path, steps: MagicMock
) -> None:
    """The run rewrites ``_src_path`` to it (#1136)."""
    where = ["--template-path", str(template), "--to-version", "HEAD"]
    code, out, err = _update(project, *where, "--yes")
    assert code == 0
    assert load_copier_answers(project)["_src_path"] == f"git+file://{template}"
    assert (
        f"This project's _src_path now points at git+file://{template}, which exists"
        " only on this machine. Set it back to gh:lbedner/aegis-stack before"
    ) in out + err


@pytest.mark.parametrize(
    ("held", "ref", "changes"),
    [
        ({}, "v0.7.0-rc2", {"_template_version": "0.7.0-rc2"}),
        ({}, "HEAD", {"_template_version": "HEAD"}),
        # A branch, not a version with its "v".
        ({}, "v-next", {"_template_version": "v-next"}),
        # Read by every later render, so it names the version that ran this;
        # a project never asked for it (the rows above) does not gain it.
        (
            {"aegis_version": "0.11.1"},
            "v0.12.1",
            {"_template_version": "0.12.1", "aegis_version": upd.aegis_version},
        ),
    ],
)
def test_the_answers_record_where_an_update_left_the_project(
    tmp_path: Path,
    steps: MagicMock,
    held: dict[str, str],
    ref: str,
    changes: dict[str, str],
) -> None:
    (tmp_path / ANSWERS).write_text(yaml.safe_dump(HELD | held))
    upd._advance_copier_tracking(tmp_path, ref, tmp_path)
    assert load_copier_answers(tmp_path) == HELD | held | {"_commit": NEW} | changes
    steps.resolve_ref_to_commit_remote.assert_not_called()


def test_an_installed_cli_resolves_the_commit_on_the_remote(
    tmp_path: Path, steps: MagicMock
) -> None:
    """Its template is a package, not a repository, and ``_commit`` stayed
    where the project was generated."""
    steps.resolve_ref_to_commit.return_value = None
    steps.resolve_ref_to_commit_remote.return_value = NEW
    (tmp_path / ANSWERS).write_text(yaml.safe_dump(HELD))
    upd._advance_copier_tracking(tmp_path, "v0.8.0", tmp_path)
    assert load_copier_answers(tmp_path) == HELD | {
        "_commit": NEW,
        "_template_version": "0.8.0",
    }
    steps.resolve_ref_to_commit_remote.assert_called_once_with(
        "v0.8.0", "https://github.com/lbedner/aegis-stack"
    )


def test_a_project_without_answers_gains_none(tmp_path: Path) -> None:
    upd._advance_copier_tracking(tmp_path, "v1.0.0", tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("ref", "version"),
    [
        ("v0.7.0-rc3", "0.7.0-rc3"),
        ("v1.0.0", "1.0.0"),
        ("v-next", "v-next"),
        ("vfeature", "vfeature"),
        ("HEAD", "HEAD"),
        ("main", "main"),
    ],
)
def test_the_version_a_ref_names(tmp_path: Path, ref: str, version: str) -> None:
    assert upd._template_version_for_ref(ref) == version
    # Nor does an installed template, no checkout, say more.
    assert upd._template_version_for_ref(ref, tmp_path) == version


def test_a_checkout_places_a_ref_after_its_release(template: Path) -> None:
    """A stored ``HEAD`` parses as no version, and turns every later
    compatibility check off (#1136)."""
    past = f"0.11.1.post1+g{git(template, 'rev-parse', '--short', 'HEAD')}"
    assert upd._template_version_for_ref("HEAD", template) == past
    assert upd.parse_version_safe(past) is not None
    assert upd._template_version_for_ref("light", template) == "0.11.1"
    assert upd._template_version_for_ref("v0.11.1", template) == "0.11.1"


def test_a_ref_is_resolved_in_a_checkout_and_on_a_remote(template: Path) -> None:
    head, release = (git(template, "rev-parse", ref) for ref in ("HEAD", "light"))
    url = f"file://{template}"
    for ref, commit in {
        "light": release,
        # Not the tag's own id, which is no commit.
        "v0.11.1": release,
        git(template, "branch", "--show-current"): head,
        # ``ls-remote`` lists names, never commits (#1353).
        head[:8]: head,
        "no-such-ref": None,
    }.items():
        assert resolve_ref_to_commit_remote(ref, url) == commit
        assert resolve_ref_to_commit(ref, template) == commit, ref
    assert resolve_ref_to_commit_remote("light", f"{url}-gone") is None
    # A whole one is taken as it is, with no remote asked.
    assert resolve_ref_to_commit_remote(NEW, f"{url}-gone") == NEW


def test_every_pin_the_template_writes_is_stamped(tmp_path: Path) -> None:
    """Both renders of an update carry the new version, so an old one reads
    as the project's own edit and is kept: a deploy agent stayed on 0.14.0,
    which has no ``deploy-agent``, and restarted forever."""
    root = Path("aegis/templates/copier-aegis-project/{{ project_slug }}")
    pin = "{{ aegis_version }}"
    texts = {
        p: p.read_text() for p in root.rglob("*.jinja") if p.name != f"{ANSWERS}.jinja"
    }
    carrying = {
        str(p.relative_to(root)).removesuffix(".jinja"): text.replace(
            "{{ project_slug }}", "app"
        )
        for p, text in texts.items()
        if pin in text
    }
    assert set(carrying) == set(upd._VERSION_PINS)
    write_tree(
        tmp_path, {n: text.replace(pin, "0.1.0") for n, text in carrying.items()}
    )

    assert upd._stamp_version(tmp_path, "0.22.0") is True

    for name, text in carrying.items():
        assert (tmp_path / name).read_text() == text.replace(pin, "0.22.0")
    assert upd._stamp_version(tmp_path, "0.22.0") is False
