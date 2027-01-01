"""Tests for ``aegis init NAME --from PATH`` rebuilding stacks from saved answers."""

from pathlib import Path
from typing import Any

import pytest
import yaml

from aegis.constants import AnswerKeys
from aegis.core import copier_manager

from ._stacks import STACK_COMBINATIONS, StackCombination
from .test_utils import run_aegis_command

_STACKS_BY_NAME: dict[str, StackCombination] = {
    combo.name: combo for combo in STACK_COMBINATIONS
}


def _comparable_answers(project_dir: Path) -> dict[str, Any]:
    """Return non-private Copier answers excluding ``aegis_version``."""
    raw = yaml.safe_load(
        (project_dir / AnswerKeys.ANSWERS_FILENAME).read_text(encoding="utf-8")
    )
    assert isinstance(raw, dict)
    return {
        k: v
        for k, v in raw.items()
        if not str(k).startswith("_") and k != "aegis_version"
    }


def _init_stack(combo: StackCombination, output_dir: Path) -> Path:
    args = [
        combo.project_name,
        "--no-interactive",
        "--yes",
        "--dev",
        "--skip-llm-sync",
        "--output-dir",
        str(output_dir),
    ]
    if combo.components:
        args.extend(["--components", ",".join(combo.components)])
    if combo.services:
        args.extend(["--services", ",".join(combo.services)])
    result = run_aegis_command("init", *args)
    assert result.success, f"init failed:\n{result.stdout}\n{result.stderr}"
    return output_dir / combo.project_slug


@pytest.mark.parametrize(
    ("stack_name", "pass_directory"),
    [
        pytest.param("worker", False, id="worker-from-file"),
        pytest.param("auth_org", True, id="auth-org-brackets-from-dir"),
    ],
)
def test_rebuild_stack_from_saved_answers_matches_original(
    tmp_path: Path, stack_name: str, pass_directory: bool
) -> None:
    """Rebuilding a stack from ``.copier-answers.yml`` produces matching answers."""
    combo = _STACKS_BY_NAME[stack_name]
    original_root = tmp_path / "original"
    rebuilt_root = tmp_path / "rebuilt"
    original_root.mkdir()
    rebuilt_root.mkdir()

    original_project = _init_stack(combo, original_root)
    source = (
        original_project
        if pass_directory
        else original_project / AnswerKeys.ANSWERS_FILENAME
    )

    result = run_aegis_command(
        "init",
        combo.project_name,
        "--from",
        str(source),
        "--yes",
        "--dev",
        "--skip-llm-sync",
        "--output-dir",
        str(rebuilt_root),
    )
    assert result.success, f"rebuild failed:\n{result.stdout}\n{result.stderr}"

    rebuilt_project = rebuilt_root / combo.project_slug
    assert rebuilt_project.is_dir()
    assert _comparable_answers(rebuilt_project) == _comparable_answers(original_project)


def test_rebuild_with_new_name_replaces_only_name_and_slug(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--from`` keeps saved answers and only updates project_name and project_slug."""
    monkeypatch.setattr(
        copier_manager, "run_post_generation_tasks", lambda *a, **kw: None
    )

    src_answers = tmp_path / "saved.yml"
    src_answers.write_text(
        yaml.safe_dump(
            {
                "_commit": "deadbeef",
                "_src_path": "/nonexistent/old/path",
                "_custom_private": "ignored",
                "aegis_version": "0.1.0",
                "project_name": "original-app",
                "project_slug": "original-app",
                "project_description": "Custom description kept verbatim",
                "author_name": "Ada Lovelace",
                "python_version": "3.13",
                "include_worker": True,
                "include_redis": True,
                "worker_backend": "taskiq",
                "include_database": True,
                "database_engine": "sqlite",
                "legacy_removed_answer": "should-be-dropped",
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    result = run_aegis_command(
        "init",
        "fresh_copy",
        "--from",
        str(src_answers),
        "--yes",
        "--dev",
        "--output-dir",
        str(out_dir),
    )
    assert result.success, f"rebuild failed:\n{result.stdout}\n{result.stderr}"

    rebuilt = out_dir / "fresh-copy"
    assert rebuilt.is_dir()
    raw = yaml.safe_load(
        (rebuilt / AnswerKeys.ANSWERS_FILENAME).read_text(encoding="utf-8")
    )
    assert raw["project_name"] == "fresh_copy"
    assert raw["project_slug"] == "fresh-copy"
    assert raw["project_description"] == "Custom description kept verbatim"
    assert raw["author_name"] == "Ada Lovelace"
    assert str(raw["python_version"]) == "3.13"
    assert raw["include_worker"] is True
    assert raw["worker_backend"] == "taskiq"
    # Obsolete and private keys from the source file are ignored.
    assert "legacy_removed_answer" not in raw
    assert "_custom_private" not in raw
    assert raw.get("_src_path") != "/nonexistent/old/path"
    # Newly gained template questions not present in the old file take defaults.
    assert raw["include_browser"] is False


def test_plugins_in_source_answers_are_reported_as_add_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plugins recorded under ``_plugins`` are not passed to Copier and are printed."""
    monkeypatch.setattr(
        copier_manager, "run_post_generation_tasks", lambda *a, **kw: None
    )

    src_answers = tmp_path / ".copier-answers.yml"
    src_answers.write_text(
        yaml.safe_dump(
            {
                "project_name": "with-plugins",
                "project_slug": "with-plugins",
                "_plugins": [
                    {"name": "acme-plugin", "version": "1.0.0"},
                    "legacy-plugin>=0.2",
                ],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    result = run_aegis_command(
        "init",
        "rebuilt-plugins",
        "--from",
        str(src_answers),
        "--yes",
        "--dev",
        "--output-dir",
        str(out_dir),
    )
    assert result.success, f"rebuild failed:\n{result.stdout}\n{result.stderr}"
    assert "aegis add acme-plugin" in result.stdout
    assert "aegis add legacy-plugin" in result.stdout
    raw = yaml.safe_load(
        (out_dir / "rebuilt-plugins" / AnswerKeys.ANSWERS_FILENAME).read_text(
            encoding="utf-8"
        )
    )
    assert "_plugins" not in raw


@pytest.mark.parametrize(
    "extra_args",
    [
        pytest.param(["--components", "redis"], id="with-components"),
        pytest.param(["--services", "auth"], id="with-services"),
        pytest.param(["--blueprint", "finance"], id="with-blueprint"),
    ],
)
def test_from_refused_with_conflicting_selection_flags(
    tmp_path: Path, extra_args: list[str]
) -> None:
    answers_file = tmp_path / ".copier-answers.yml"
    answers_file.write_text("project_name: demo\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    result = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(answers_file),
        *extra_args,
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not result.success
    assert list(out_dir.iterdir()) == []


def test_from_refuses_missing_or_invalid_answers_before_writing(
    tmp_path: Path,
) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # Missing file
    missing = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(tmp_path / "does-not-exist.yml"),
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not missing.success
    assert list(out_dir.iterdir()) == []

    # Directory without .copier-answers.yml
    empty_dir = tmp_path / "empty-dir"
    empty_dir.mkdir()
    missing_in_dir = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(empty_dir),
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not missing_in_dir.success
    assert list(out_dir.iterdir()) == []

    # Malformed YAML
    bad_yaml = tmp_path / "bad.yml"
    bad_yaml.write_text("key: [unclosed\n", encoding="utf-8")
    malformed = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(bad_yaml),
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not malformed.success
    assert list(out_dir.iterdir()) == []

    # Non-mapping YAML
    list_yaml = tmp_path / "list.yml"
    list_yaml.write_text("- item1\n- item2\n", encoding="utf-8")
    non_mapping = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(list_yaml),
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not non_mapping.success
    assert list(out_dir.iterdir()) == []


def test_from_refuses_existing_directory_without_force_and_honors_confirmation(
    tmp_path: Path,
) -> None:
    answers_file = tmp_path / ".copier-answers.yml"
    answers_file.write_text("project_name: demo\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    # Existing folder refused without --force
    existing = out_dir / "demo"
    existing.mkdir()
    sentinel = existing / "keep.txt"
    sentinel.write_text("do not delete", encoding="utf-8")

    refused = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(answers_file),
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not refused.success
    assert sentinel.read_text(encoding="utf-8") == "do not delete"

    # Confirmation prompt (no --yes): answering "n" cancels without writing
    cancelled = run_aegis_command(
        "init",
        "other-demo",
        "--from",
        str(answers_file),
        "--output-dir",
        str(out_dir),
        says="n\n",
    )
    assert cancelled.returncode == 0
    assert not (out_dir / "other-demo").exists()


def test_force_only_replaces_destination_and_preserves_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        copier_manager, "generate_with_copier_from_answers", lambda *a, **kw: None
    )
    source = tmp_path / "my_app"
    source.mkdir()
    answers = source / AnswerKeys.ANSWERS_FILENAME
    answers.write_text("project_name: original\n", encoding="utf-8")
    dest = tmp_path / "my-app"
    dest.mkdir()
    result = run_aegis_command(
        "init",
        "my_app",
        "--from",
        str(source),
        "--force",
        "--yes",
        "--output-dir",
        str(tmp_path),
    )
    assert result.success
    assert answers.is_file()
    assert not dest.exists()

    dest.mkdir()
    inside = dest / AnswerKeys.ANSWERS_FILENAME
    inside.write_text("project_name: original\n", encoding="utf-8")
    refused = run_aegis_command(
        "init",
        "my-app",
        "--from",
        str(dest),
        "--force",
        "--yes",
        "--output-dir",
        str(tmp_path),
    )
    assert not refused.success
    assert inside.is_file()


def test_from_rejects_empty_path_empty_flags_and_bad_python_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd_answers = tmp_path / AnswerKeys.ANSWERS_FILENAME
    cwd_answers.write_text("project_name: cwd-app\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    monkeypatch.chdir(tmp_path)

    for blank in ("", "   "):
        res = run_aegis_command(
            "init", "demo", "--from", blank, "--yes", "--output-dir", str(out_dir)
        )
        assert not res.success
        assert list(out_dir.iterdir()) == []

    for flag in ("--components", "--services", "--blueprint"):
        res = run_aegis_command(
            "init",
            "demo",
            "--from",
            str(cwd_answers),
            flag,
            "",
            "--yes",
            "--output-dir",
            str(out_dir),
        )
        assert not res.success
        assert list(out_dir.iterdir()) == []

    bad_py = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(cwd_answers),
        "--python-version",
        "2.7",
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not bad_py.success
    assert list(out_dir.iterdir()) == []


def test_force_preserves_existing_dir_on_failure_and_rejects_non_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = tmp_path / AnswerKeys.ANSWERS_FILENAME
    answers.write_text("project_name: demo\n", encoding="utf-8")
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    existing = out_dir / "demo"
    existing.mkdir()
    keep = existing / "keep.txt"
    keep.write_text("precious", encoding="utf-8")

    def boom(*args: object, **kwargs: object) -> None:
        (out_dir / "demo").mkdir(exist_ok=True)
        raise RuntimeError("render failed")

    monkeypatch.setattr(copier_manager, "generate_with_copier_from_answers", boom)
    failed = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(answers),
        "--force",
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not failed.success
    assert keep.read_text(encoding="utf-8") == "precious"

    # Rollback also handles a partial regular file left at destination
    def boom_file(*args: object, **kwargs: object) -> None:
        (out_dir / "demo").write_text("partial", encoding="utf-8")
        raise RuntimeError("file render failed")

    monkeypatch.setattr(copier_manager, "generate_with_copier_from_answers", boom_file)
    failed_file = run_aegis_command(
        "init",
        "demo",
        "--from",
        str(answers),
        "--force",
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not failed_file.success
    assert keep.read_text(encoding="utf-8") == "precious"
    assert not any(p.name.startswith(".demo.aegis-backup-") for p in out_dir.iterdir())

    # Regular file at destination -> clean CLI error (no unhandled traceback)
    file_dest = out_dir / "filedest"
    file_dest.write_text("not a dir", encoding="utf-8")
    res_file = run_aegis_command(
        "init",
        "filedest",
        "--from",
        str(answers),
        "--force",
        "--yes",
        "--output-dir",
        str(out_dir),
    )
    assert not res_file.success
    assert "not a regular directory" in res_file.stderr.lower()
    assert file_dest.read_text(encoding="utf-8") == "not a dir"

    # Dangling Windows junction at destination -> refused before invoking Copier
    import sys

    if sys.platform == "win32":
        import subprocess

        junc = out_dir / "juncdest"
        missing_target = tmp_path / "does-not-exist"
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junc), str(missing_target)],
            check=True,
            capture_output=True,
        )
        try:
            res_junc = run_aegis_command(
                "init",
                "juncdest",
                "--from",
                str(answers),
                "--force",
                "--yes",
                "--output-dir",
                str(out_dir),
            )
            assert not res_junc.success
            assert "not a regular directory" in res_junc.stderr.lower()
        finally:
            junc.rmdir()


def test_extract_plugin_names_normalizes_dicts_markers_and_urls() -> None:
    names = copier_manager.extract_plugin_names(
        {
            "_plugins": [
                {"name": "acme-plugin>=1.0"},
                "acme-plugin>=2.0",
                "other-plugin>=0.5",
                "other-plugin==0.9",
                {"name": "  padded  "},
                "padded",
                "marker-pkg; python_version>='3.11'",
                "marker-pkg @ https://example.com/marker.whl",
                {"name": ""},
                None,
            ]
        }
    )
    assert names == ["acme-plugin", "other-plugin", "padded", "marker-pkg"]


def test_copier_question_types_reads_target_git_ref_not_working_tree(
    tmp_path: Path,
) -> None:
    import subprocess

    repo = tmp_path / "tpl"
    repo.mkdir()
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=repo,
        check=True,
        capture_output=True,
    )

    (repo / "copier.yml").write_text(
        "project_name:\n  type: str\nold_opt:\n  type: str\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "add", "copier.yml"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-m", "v1"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(["git", "tag", "v1.0.0"], cwd=repo, check=True, capture_output=True)

    (repo / "copier.yml").write_text(
        "project_name:\n  type: str\nhead_opt:\n  type: bool\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "add", "copier.yml"], cwd=repo, check=True, capture_output=True
    )
    subprocess.run(
        ["git", "commit", "-m", "v2"], cwd=repo, check=True, capture_output=True
    )

    # Uncommitted working-tree edit
    (repo / "copier.yml").write_text(
        "project_name:\n  type: str\nhead_opt:\n  type: bool\nuncommitted_opt:\n  type: str\n",
        encoding="utf-8",
    )

    v1_types = copier_manager._copier_question_types(
        repo, vcs_ref="1.0.0", dev_mode=False
    )
    assert v1_types == {"project_name": "str", "old_opt": "str"}

    head_types = copier_manager._copier_question_types(repo, dev_mode=False)
    assert head_types == {"project_name": "str", "head_opt": "bool"}

    dev_types = copier_manager._copier_question_types(repo, dev_mode=True)
    assert dev_types == {
        "project_name": "str",
        "head_opt": "bool",
        "uncommitted_opt": "str",
    }
