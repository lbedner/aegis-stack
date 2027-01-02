"""How ``aegis update`` lands a new template version in a project: what is
taken, merged, kept, removed or reported, file by file."""

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import call, patch

import pytest
import yaml

from aegis.constants import AnswerKeys
from aegis.core.copier_manager import load_copier_answers
from aegis.core.post_gen_tasks import cleanup_components
from aegis.core.template_cleanup import (
    RemovedEnvKey,
    SyncResult,
    TemplateRenderUnavailableError,
    _reconcile_new_answer_keys,
    _should_skip_sync,
    cleanup_nested_project_directory,
    merge_three_way_text,
    removed_env_keys,
    ruff_executable,
    stale_env_defaults,
    sync_template_changes,
)
from tests._files import write_tree

# A project's or a render's files by path; a folder with nothing in it is
# ``"app/": ""``.
Files = dict[str, str]
ANSWERS = AnswerKeys.ANSWERS_FILENAME
TEXT, OTHER, CODE = "app/config.txt", "app/other.txt", "app/config.py"
REJECTED = f"{TEXT}.rej"
CARD = "app/components/frontend/dashboard/cards/storage_card.py"
UNWRITABLE = "Read-only file system"


def _read(root: Path) -> Files:
    found = [p for p in root.rglob("*") if ".ruff_cache" not in p.parts]
    return {
        f"{path.relative_to(root)}{'/' if path.is_dir() else ''}": (
            "" if path.is_dir() else path.read_text()
        )
        for path in found
        if path.is_file() or not any(path.iterdir())
    }


def _sync(
    root: Path,
    project: Files,
    old: Files | None,
    new: Files,
    changed: set[str] | None = None,
    **answers: Any,
) -> SyncResult:
    """Update ``project``, written to ``root``, from the version that renders
    as ``old`` (None: not known) to the one that renders as ``new``."""
    write_tree(root, project)

    def run_copy(dst_path: str, **_: object) -> None:
        rendered = old if Path(dst_path).name == "old" else new
        write_tree(Path(dst_path) / "demo", rendered or {})

    with patch("copier.run_copy", side_effect=run_copy):
        return sync_template_changes(
            root,
            {"project_slug": "demo", "include_storage": False} | answers,
            "gh:test/repo",
            "v2.0.0",
            template_changed_files=changed,
            old_commit=None if old is None else "abc123",
        )


@pytest.mark.parametrize(
    ("project", "old", "new", "changed", "result", "after"),
    [
        pytest.param(
            {TEXT: "a", OTHER: "a"},
            {TEXT: "a", OTHER: "a"},
            {TEXT: "b", OTHER: "b"},
            None,
            SyncResult(synced=[TEXT, OTHER]),
            {TEXT: "b", OTHER: "b"},
            id="untouched files are updated",
        ),
        pytest.param(
            {TEXT: "a", OTHER: "a"},
            {TEXT: "a", OTHER: "a"},
            {TEXT: "b", OTHER: "b"},
            {TEXT},
            SyncResult(synced=[TEXT]),
            {TEXT: "b", OTHER: "a"},
            id="only those the template changed",
        ),
        pytest.param(
            {TEXT: "a"},
            {TEXT: "a"},
            {TEXT: "b"},
            set(),
            SyncResult(),
            {TEXT: "a"},
            id="none where it changed none",
        ),
        pytest.param(
            {TEXT: "mine"},
            {TEXT: "a"},
            {TEXT: "a"},
            None,
            SyncResult(),
            {TEXT: "mine"},
            id="an edit of a file the template left alone",
        ),
        pytest.param(
            {TEXT: "mine\n2\n3\n"},
            {TEXT: "1\n2\n3\n"},
            {TEXT: "1\n2\ntheirs\n"},
            None,
            SyncResult(synced=[TEXT]),
            {TEXT: "mine\n2\ntheirs\n"},
            id="edits on both sides are merged",
        ),
        pytest.param(
            {TEXT: "mine\n2\n"},
            {TEXT: "1\n2\n"},
            {TEXT: "theirs\n2\n"},
            None,
            SyncResult(conflicts=[TEXT]),
            {
                TEXT: "<<<<<<< your project\nmine\n=======\ntheirs\n"
                ">>>>>>> new template\n2\n"
            },
            id="the same line edited on both sides conflicts",
        ),
        # ``git merge-file`` exits with the number of conflicts: two were once
        # read as a failure, and the user's file overwritten.
        pytest.param(
            {TEXT: "mine\n1\n2\n3\n4\n5\nmine\n"},
            {TEXT: "top\n1\n2\n3\n4\n5\nend\n"},
            {TEXT: "theirs\n1\n2\n3\n4\n5\ntheirs\n"},
            None,
            SyncResult(conflicts=[TEXT]),
            {
                TEXT: "<<<<<<< your project\nmine\n=======\ntheirs\n"
                ">>>>>>> new template\n1\n2\n3\n4\n5\n"
                "<<<<<<< your project\nmine\n=======\ntheirs\n"
                ">>>>>>> new template\n"
            },
            id="and so do two such lines",
        ),
        # With no base, an edit cannot be told from a template change, and
        # overwriting it is data loss (#773): the new one goes beside it.
        pytest.param(
            {TEXT: "mine"},
            None,
            {TEXT: "b"},
            None,
            SyncResult(conflicts=[TEXT]),
            {TEXT: "mine", REJECTED: "b"},
            id="no older version to compare with",
        ),
        # A service added since: its files are not in the recorded version.
        pytest.param(
            {TEXT: "mine"},
            {},
            {TEXT: "b"},
            None,
            SyncResult(conflicts=[TEXT]),
            {TEXT: "mine", REJECTED: "b"},
            id="a file the older version lacks",
        ),
        pytest.param(
            {TEXT: "a"},
            None,
            {TEXT: "a"},
            None,
            SyncResult(),
            {TEXT: "a"},
            id="the same already",
        ),
        pytest.param(
            {},
            None,
            {TEXT: "b"},
            None,
            SyncResult(),
            {},
            id="a missing file may have been deleted",
        ),
        # Copier can merge a new module's importers and not write the module
        # (#775). A whole-file gate that is off renders to a newline, which
        # init sweeps; an ``__init__.py`` is empty and wanted.
        pytest.param(
            {},
            {},
            {"app/new.py": "x = 1\n", "app/pkg/__init__.py": "", "tests/off.py": "\n"},
            {"app/new.py", "app/pkg/__init__.py", "tests/off.py"},
            SyncResult(synced=["app/new.py", "app/pkg/__init__.py"]),
            {"app/new.py": "x = 1\n", "app/pkg/__init__.py": ""},
            id="new files are written, but no empty one",
        ),
        # An installed CLI has no template repository to ask what changed: the
        # two renders say it.
        pytest.param(
            {},
            {"app/deleted.py": "x", "app/icons.html": "a"},
            {"app/deleted.py": "x", "app/icons.html": "b", "app/new.py": "y"},
            None,
            SyncResult(synced=["app/icons.html", "app/new.py"]),
            {"app/icons.html": "b", "app/new.py": "y"},
            id="what changed is read off the renders",
        ),
        # The raw render has every component's files.
        pytest.param(
            {},
            {"app/keep.py": "x"},
            {"app/keep.py": "x", CARD: "# card"},
            {"app/keep.py", CARD},
            SyncResult(synced=["app/keep.py"]),
            {"app/keep.py": "x"},
            id="nothing of a component the stack lacks",
        ),
        pytest.param(
            {".env": "SECRET=mine", "app/mine.py": "x"},
            {".env": "SECRET=a"},
            {".env": "SECRET=b"},
            None,
            SyncResult(),
            {".env": "SECRET=mine", "app/mine.py": "x"},
            id="the user's own files",
        ),
        # Left behind, a module moved into a package of its name is code that
        # nothing runs and nothing reports.
        pytest.param(
            {"app/models.py": "x"},
            {"app/models.py": "x"},
            {"app/models/__init__.py": "x"},
            None,
            SyncResult(synced=["app/models/__init__.py"], removed=["app/models.py"]),
            {"app/models/__init__.py": "x"},
            id="a file the template dropped",
        ),
        pytest.param(
            {"app/models.py": "x = 'mine'"},
            {"app/models.py": "x = 1"},
            {"app/models/__init__.py": "x = 1"},
            None,
            SyncResult(synced=["app/models/__init__.py"], stale=["app/models.py"]),
            {"app/models.py": "x = 'mine'", "app/models/__init__.py": "x = 1"},
            id="a dropped file the user edited",
        ),
        pytest.param(
            {"app/models.py": "x"},
            None,
            {"app/models/__init__.py": "x"},
            None,
            SyncResult(),
            {"app/models.py": "x"},
            id="dropped or the user's own, not known",
        ),
        pytest.param(
            {".env": "SECRET=a"},
            {".env": "SECRET=a"},
            {},
            None,
            SyncResult(),
            {".env": "SECRET=a"},
            id="a skipped file is not dropped",
        ),
        # Init imports what it generates, so a package has bytecode, and with
        # its folder left it is still a package.
        pytest.param(
            {"app/old/pkg/mod.py": "x", "app/old/pkg/__pycache__/mod.pyc": "0"},
            {"app/old/pkg/mod.py": "x"},
            {"app/new.py": "x"},
            None,
            SyncResult(synced=["app/new.py"], removed=["app/old/pkg/mod.py"]),
            {"app/new.py": "x"},
            id="a dropped package goes with its folders",
        ),
        # Python imports the package, so a module written beside it is dead.
        pytest.param(
            {"app/api/__init__.py": "mine"},
            {},
            {"app/api.py": "b"},
            None,
            SyncResult(shadowed=["app/api.py"]),
            {"app/api/__init__.py": "mine"},
            id="a module the project made a package",
        ),
        pytest.param(
            {"app/api/": ""},
            {},
            {"app/api.py": "b"},
            None,
            SyncResult(synced=["app/api.py"]),
            {"app/api/": "", "app/api.py": "b"},
            id="a plain folder is no package",
        ),
    ],
)
def test_what_becomes_of_a_file(
    tmp_path: Path,
    project: Files,
    old: Files | None,
    new: Files,
    changed: set[str] | None,
    result: SyncResult,
    after: Files,
) -> None:
    assert _sync(tmp_path, project, old, new, changed) == result
    assert _read(tmp_path) == after


# A block that is off leaves blank lines in a render, which init's formatting
# took out of the project.
OLD = "A = 1\n\n\n\n\n\nB = 2\n"
NEW = "A = 1\n\n\n\n\n\n\n\n\nB = 2\nC = 3\n"
FORMATTED = "A = 1\n\n\nB = 2\n"
EDITED = "A = 111\n\n\nB = 2\n"
LINTED = '[tool.ruff.lint]\nselect = ["E", "F", "I"]\n'
IMPORTS = "from typing import Any, Literal\n\n"
BODY = (
    'MODE: Literal["a"] = "a"\n\n\ndef one() -> int:\n    return {}\n\n\n'
    "def two() -> int:\n    return 2\n"
)
ADDED = "\n\nEXTRA: dict[str, Any] = {}\n"


@pytest.mark.xdist_group("generated_stacks")  # ruff fails under a loaded run
@pytest.mark.parametrize(
    ("project", "old", "new", "result", "after"),
    [
        pytest.param(
            {CODE: FORMATTED},
            {CODE: OLD},
            {CODE: NEW},
            SyncResult(synced=[CODE]),
            {CODE: NEW},
            id="an unedited file",
        ),
        pytest.param(
            {CODE: EDITED},
            {CODE: OLD},
            {CODE: NEW},
            SyncResult(synced=[CODE]),
            {CODE: f"{EDITED}C = 3\n"},
            id="an edited file",
        ),
        pytest.param(
            {CODE: EDITED},
            {CODE: OLD},
            {CODE: NEW.removesuffix("C = 3\n")},
            SyncResult(),
            {CODE: EDITED},
            id="a change of formatting only",
        ),
        pytest.param(
            {"app/old.py": FORMATTED},
            {"app/old.py": OLD},
            {"app/new.py": OLD},
            SyncResult(synced=["app/new.py"], removed=["app/old.py"]),
            {"app/new.py": OLD},
            id="a dropped file",
        ),
        # #1901: the project's lint dropped an import only a new block uses,
        # which is not the user's edit: it comes back with the block.
        pytest.param(
            {
                "pyproject.toml": LINTED,
                CODE: "from typing import Literal\n\n" + BODY.format("10  # mine"),
            },
            {"pyproject.toml": LINTED, CODE: IMPORTS + BODY.format(1)},
            {"pyproject.toml": LINTED, CODE: IMPORTS + BODY.format(1) + ADDED},
            SyncResult(synced=[CODE]),
            {
                "pyproject.toml": LINTED,
                CODE: IMPORTS + BODY.format("10  # mine") + ADDED,
            },
            id="an import the lint dropped",
        ),
    ],
)
def test_formatting_is_no_edit(
    tmp_path: Path,
    project: Files,
    old: Files,
    new: Files,
    result: SyncResult,
    after: Files,
) -> None:
    assert _sync(tmp_path, project, old, new) == result
    assert _read(tmp_path) == after


@pytest.mark.xdist_group("generated_stacks")
def test_a_pyproject_merged_into_a_broken_one(tmp_path: Path) -> None:
    """The project and the template each added ``[tool.djlint]``. It is a
    conflict, so nothing runs against it; and it is merged last, as ruff reads
    it: merged first, every Python file after it fell back to a merge that
    reads formatting as edits."""
    ruff = "[tool.ruff]\nline-length = 88\n"
    mine, theirs = '\n[tool.djlint]\na = "1"\n', '[tool.djlint]\na = "2"\n'
    code = "tests/test_it.py"  # after pyproject.toml by name
    result = _sync(
        tmp_path,
        {"pyproject.toml": ruff + mine, code: EDITED},
        {"pyproject.toml": ruff, code: OLD},
        {"pyproject.toml": ruff + theirs, code: NEW},
    )
    assert result == SyncResult(synced=[code], conflicts=["pyproject.toml"])
    assert _read(tmp_path)[code] == f"{EDITED}C = 3\n"


def test_a_worker_backends_change_reaches_its_plain_name(tmp_path: Path) -> None:
    """Git names ``broker_taskiq.py``; init renamed it to ``broker.py``."""
    plain, variant = (f"app/components/worker/broker{n}.py" for n in ("", "_taskiq"))
    queues = {"app/components/worker/queues/__init__.py": ""}
    result = _sync(
        tmp_path,
        queues | {plain: "# old"},
        queues | {variant: "# old"},
        queues | {variant: "# new"},
        {variant},
        include_worker=True,
        worker_backend="taskiq",
    )
    assert result == SyncResult(synced=[plain])
    assert _read(tmp_path) == queues | {plain: "# new"}


@pytest.mark.parametrize("error", [RuntimeError("Connection reset by peer"), None])
@pytest.mark.parametrize(
    ("version", "named"), [("new", "version v2.0.0"), ("old", "version abc123")]
)
def test_a_version_that_does_not_render_stops_the_update(
    tmp_path: Path, version: str, named: str, error: Exception | None
) -> None:
    """Whether copier raises or writes nothing (#1149). Read as "no changes",
    the project was stamped as updated with nothing applied; with no older
    version, every file in it became a conflict. Retrying is the fix."""
    write_tree(tmp_path, {TEXT: "mine"})

    def run_copy(dst_path: str, **_: object) -> None:
        if Path(dst_path).name != version:
            write_tree(Path(dst_path) / "demo", {TEXT: "b"})
        elif error:
            raise error

    with (
        patch("copier.run_copy", side_effect=run_copy),
        pytest.raises(TemplateRenderUnavailableError, match=named),
    ):
        sync_template_changes(
            tmp_path, {"project_slug": "demo"}, "gh:x", "v2.0.0", old_commit="abc123"
        )
    assert _read(tmp_path) == {TEXT: "mine"}


def test_a_merge_that_fails_keeps_the_users_file(tmp_path: Path) -> None:
    """255 is ``git merge-file`` itself failing, with nothing to write. It may
    have been killed by a machine under load, so it is tried again, each time
    later."""
    run = subprocess.run

    def fail_merges(args: list[str], **kwargs: Any) -> Any:
        if args[:2] == ["git", "merge-file"]:
            return subprocess.CompletedProcess(args, 255, stdout=b"", stderr=b"")
        return run(args, **kwargs)

    mine = {CODE: "A = 111\nB = 2\nC = 3\n"}
    with (
        patch("aegis.core.template_cleanup.subprocess.run", side_effect=fail_merges),
        patch("aegis.core.template_cleanup.time") as clock,  # subprocess sleeps too
    ):
        result = _sync(
            tmp_path,
            mine,
            {CODE: "A = 1\nB = 2\nC = 3\n"},
            {CODE: "A = 1\nB = 2\nC = 4\n"},
        )
    assert clock.sleep.call_args_list == [call(seconds) for seconds in range(1, 6)]
    assert result == SyncResult(conflicts=[CODE])
    assert _read(tmp_path) == mine


def test_a_file_that_cannot_be_written_is_reported(tmp_path: Path) -> None:
    with patch.object(Path, "write_bytes", side_effect=OSError(UNWRITABLE)):
        result = _sync(tmp_path, {TEXT: "a"}, {TEXT: "a"}, {TEXT: "b"})
    assert result == SyncResult(conflicts=[TEXT])


def test_a_conflict_names_its_sides() -> None:
    """Git's default is the files' paths, here in a temp folder (#1134)."""
    assert merge_three_way_text("mine\n", "base\n", "theirs\n") == (
        1,
        "<<<<<<< your project\nmine\n=======\ntheirs\n>>>>>>> new template\n",
    )


@pytest.mark.parametrize(
    ("path", "skipped"),
    [
        (".copier-answers.yml", True),
        (".env", True),
        (".python-version", True),
        (".venv/lib/python3.11/site-packages/foo.py", True),
        ("__pycache__/module.cpython-311.pyc", True),
        ("app/__pycache__/foo.txt", True),
        ("module.pyc", True),
        ("app/services/ai/agent.pyc", True),
        ("app/__init__.py", False),
        ("app/services/ai/agent.py", False),
        ("pyproject.toml", False),
        ("app/components/frontend/theme.py", False),
    ],
)
def test_what_an_update_never_reads(path: str, skipped: bool) -> None:
    assert _should_skip_sync(path) is skipped


@pytest.mark.parametrize(
    ("project", "new", "added"),
    [
        (
            {"project_slug": "x"},
            {"project_slug": "x", "postgres_provider": "container"},
            ["postgres_provider"],
        ),
        ({"postgres_provider": "neon"}, {"postgres_provider": "container"}, []),
        # Copier's own, and this render is thrown away.
        ({"project_slug": "x"}, {"_commit": "deadbeef", "_src_path": "gh:tmp"}, []),
    ],
)
def test_a_new_question_is_answered_as_the_template_does(
    tmp_path: Path, project: dict[str, str], new: dict[str, str], added: list[str]
) -> None:
    write_tree(tmp_path / "project", {ANSWERS: yaml.safe_dump(project)})
    write_tree(tmp_path / "new", {ANSWERS: yaml.safe_dump(new)})
    assert _reconcile_new_answer_keys(tmp_path / "project", tmp_path / "new") == added
    after = load_copier_answers(tmp_path / "project")
    assert after == project | {key: new[key] for key in added}


@pytest.mark.parametrize(
    "project",
    [{}, {ANSWERS: "- not\n- a mapping\n"}, {ANSWERS: "key: : : broken\n  - [\n"}],
    ids=["none", "a list", "no yaml"],
)
def test_answers_that_cannot_be_read_are_left(tmp_path: Path, project: Files) -> None:
    write_tree(tmp_path / "project", project)
    write_tree(tmp_path / "new", {ANSWERS: "postgres_provider: container\n"})
    assert _reconcile_new_answer_keys(tmp_path / "project", tmp_path / "new") == []
    assert _read(tmp_path / "project") == project


def test_answers_that_cannot_be_written_stop_the_update(tmp_path: Path) -> None:
    """Copier would render with the template's own defaults for them."""
    write_tree(tmp_path / "project", {ANSWERS: "project_slug: x\n"})
    write_tree(tmp_path / "new", {ANSWERS: "include_storage: true\n"})
    with (
        patch.object(Path, "write_text", side_effect=OSError(UNWRITABLE)),
        pytest.raises(TemplateRenderUnavailableError, match=UNWRITABLE),
    ):
        _reconcile_new_answer_keys(tmp_path / "project", tmp_path / "new")


@pytest.mark.parametrize(
    ("project", "nested", "moved"),
    [
        ({"a.py": "mine"}, {}, []),
        ({}, {"a.py": "x", "app/new/b.py": "y"}, ["a.py", "app/new/b.py"]),
        # Merged by the sync that follows.
        ({"a.py": "mine"}, {"a.py": "x"}, []),
        # A whole-file gate that is off renders to a newline.
        ({}, {"app/pkg/__init__.py": "", "off.py": "\n"}, ["app/pkg/__init__.py"]),
    ],
)
def test_new_files_move_out_of_copiers_folder(
    tmp_path: Path, project: Files, nested: Files, moved: list[str]
) -> None:
    write_tree(
        tmp_path, project | {f"demo/{name}": text for name, text in nested.items()}
    )
    assert sorted(cleanup_nested_project_directory(tmp_path, "demo")) == moved
    assert _read(tmp_path) == project | {name: nested[name] for name in moved}


def test_nothing_is_touched_without_a_slug(tmp_path: Path) -> None:
    write_tree(tmp_path, {TEXT: "mine"})
    assert cleanup_nested_project_directory(tmp_path, "") == []
    assert sync_template_changes(tmp_path, {}, "gh:x", "v2.0.0") == SyncResult()
    assert _read(tmp_path) == {TEXT: "mine"}


AI_FILES = {
    "app/services/ai/__init__.py": "x",
    "app/services/ai/agent.py": "x",
    "app/components/backend/api/ai/router.py": "x",
}
# The card imports through the services' aggregate, and it has migrations.
DOCUMENTS_NEEDS = {
    "app/components/frontend/dashboard/cards/services_card.py": "x",
    "alembic/env.py": "x",
}


@pytest.mark.parametrize(
    ("answers", "new", "left"),
    [
        (
            {"include_ai": False},
            AI_FILES,
            {"app/services/": "", "app/components/backend/api/": ""},
        ),
        ({"include_ai": True}, AI_FILES, AI_FILES),
        (
            {"include_documents": True, "include_database": True},
            DOCUMENTS_NEEDS,
            DOCUMENTS_NEEDS,
        ),
    ],
)
def test_new_files_stay_only_where_the_stack_has_their_service(
    tmp_path: Path, answers: dict[str, bool], new: Files, left: Files
) -> None:
    write_tree(tmp_path / "demo", new)
    moved = cleanup_nested_project_directory(tmp_path, "demo")
    assert sorted(moved) == sorted(new)
    cleanup_components(tmp_path, {"project_slug": "demo"} | answers)
    assert _read(tmp_path) == left


def test_the_projects_own_ruff_formats_it(tmp_path: Path) -> None:
    """Init formats with it, and another version may format differently."""
    tools_own = ruff_executable(None)
    assert tools_own is not None
    assert ruff_executable(tmp_path) == tools_own
    write_tree(tmp_path, {".venv/bin/ruff": "#!/bin/sh\n"})
    assert ruff_executable(tmp_path) == str(tmp_path / ".venv/bin/ruff")


BASE = """
from pydantic_settings import BaseSettings

class ErrorSettings(BaseSettings):
    ERROR_LIMIT: int = 10

class SettingsBase(ErrorSettings):
    BROWSER_URL: str = ""
"""
CONFIG = '''
from app.core.base import SettingsBase

class Settings(SettingsBase):
    """Docs."""
    PROJECT_NAME: str = "x"
    DATABASE_URL_LOCAL: str | None = None
    model_config = {"extra": "forbid"}

    @property
    def derived(self) -> str:
        return "not a field"
'''


def test_env_keys_the_settings_no_longer_have(tmp_path: Path) -> None:
    """#1020: ``Settings`` forbids extra keys, so each crashes the next boot.
    ``.env`` holds credentials: it is reported on, never edited."""
    env = (
        "PROJECT_NAME=demo\n"
        "DOCS_AUTH_ENABLED=true\n"
        "DATABASE_URL_LOCAL=sqlite:///x\n"
        "SOME_OLD_THING=1\n"
        "# COMMENTED_OUT=1\n"
        "\n"
        "derived=1\n"
        # Declared by a class that ``Settings`` inherits, or one of its own.
        "BROWSER_URL=ws://browser:3000/\n"
        "ERROR_LIMIT=5\n"
    )
    assert removed_env_keys(tmp_path) == []
    write_tree(tmp_path, {".env": env})
    assert removed_env_keys(tmp_path) == []  # nothing to compare with
    write_tree(tmp_path, {"app/core/config.py": CONFIG, "app/core/base.py": BASE})
    renamed = "set DOCS_USERNAME and DOCS_PASSWORD instead"
    assert removed_env_keys(tmp_path) == [
        RemovedEnvKey("DOCS_AUTH_ENABLED", renamed),
        RemovedEnvKey("SOME_OLD_THING", None),
        RemovedEnvKey("derived", None),
    ]
    assert (tmp_path / ".env").read_text() == env


def test_a_settings_class_may_share_the_name_of_the_one_it_inherits(
    tmp_path: Path,
) -> None:
    config = (
        "from app.core.base import Settings\n\nclass Settings(Settings):\n    A: int\n"
    )
    base = "class Settings:\n    B: int\n"
    files = {"app/core/config.py": config, "app/core/base/__init__.py": base}
    write_tree(tmp_path, {**files, ".env": "A=1\nB=2\nC=3\n"})
    assert [each.key for each in removed_env_keys(tmp_path)] == ["C"]


@pytest.mark.parametrize(
    ("project", "stale"),
    [
        ({".env": "AEGIS_STACK_TAG=aegis-stack:latest\nAPP_ENV=dev\n"}, True),
        ({".env": "AEGIS_STACK_TAG=sector-7g:latest\n"}, False),
        ({}, False),
    ],
)
def test_an_image_tag_every_project_shares(
    tmp_path: Path, project: Files, stale: bool
) -> None:
    """#1027: two projects on one machine ran each other's build."""
    write_tree(tmp_path, project)
    found = stale_env_defaults(tmp_path, {"project_slug": "sector-7g"})
    assert [each.key for each in found] == ["AEGIS_STACK_TAG"] * stale
    assert all("=sector-7g:latest" in str(each.replacement) for each in found)
    assert _read(tmp_path) == project


def test_sync_updates_migration_tools_when_project_has_revisions(
    tmp_path: Path,
) -> None:
    """#2784: _prune_render keeps alembic/migration tools on renders when the
    target project has revisions, so template updates reach them."""
    rev = "alembic/versions/001_journal.py"
    env = "alembic/env.py"
    tool = "app/cli/migrate_fix.py"
    skill = ".claude/skills/add-model-and-migration/SKILL.md"

    project = {
        rev: "revision = '001'\n",
        env: "old env\n",
        tool: "old tool\n",
        skill: "old skill\n",
    }
    old_render = {
        "alembic/versions/.gitkeep": "",
        env: "old env\n",
        tool: "old tool\n",
        skill: "old skill\n",
    }
    new_render = {
        "alembic/versions/.gitkeep": "",
        env: "new env\n",
        tool: "new tool\n",
        skill: "new skill\n",
    }

    result = _sync(
        tmp_path,
        project,
        old_render,
        new_render,
        _plugins=[{"name": "journal"}],
    )

    assert (tmp_path / rev).read_text() == "revision = '001'\n"
    assert (tmp_path / env).read_text() == "new env\n"
    assert (tmp_path / tool).read_text() == "new tool\n"
    assert (tmp_path / skill).read_text() == "new skill\n"
    synced_posix = {Path(p).as_posix() for p in result.synced}
    assert {env, tool, skill} <= synced_posix


def test_sync_does_not_resurrect_alembic_when_project_has_no_revisions(
    tmp_path: Path,
) -> None:
    """#2784: a project with neither built-in migrations nor revisions never
    receives alembic/ or migration tools during an update."""
    tool = "app/cli/migrate_fix.py"
    skill = ".claude/skills/add-model-and-migration/SKILL.md"
    old_render = {
        TEXT: "a",
        "alembic/versions/.gitkeep": "",
        "alembic/env.py": "old env\n",
        tool: "old tool\n",
        skill: "old skill\n",
    }
    new_render = {
        TEXT: "b",
        "alembic/versions/.gitkeep": "",
        "alembic/env.py": "new env\n",
        tool: "new tool\n",
        skill: "new skill\n",
    }

    _sync(tmp_path, {TEXT: "a"}, old_render, new_render)

    assert (tmp_path / TEXT).read_text() == "b"
    assert not (tmp_path / "alembic").exists()
    assert not (tmp_path / tool).exists()
    assert not (tmp_path / skill).exists()
