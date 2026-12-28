"""An update's own bookkeeping: the backup it can go back to, the conflicts it
reports, the changelog it shows and the versions it can go to."""

import re
from pathlib import Path
from urllib.error import URLError

import pytest

from aegis.core.copier_updater import (
    _format_commits_as_changelog,
    _get_changelog_from_github,
    analyze_conflict_files,
    cleanup_backup_tag,
    conflict_lines,
    create_backup_point,
    format_conflict_report,
    get_available_versions,
    get_latest_version,
    rollback_to_backup,
)
from tests._files import write_tree
from tests._git import git, repo
from tests._urlopen import answer_urlopen

REPO = "https://github.com/test/repo"
URLOPEN = "urllib.request.urlopen"
MARKED = "<<<<<<< ours\n1\n=======\n2\n>>>>>>> theirs\n"


def _commit(repo: Path, content: str) -> None:
    (repo / "test.txt").write_text(content)
    git(repo, "add", ".")
    git(repo, "commit", "-m", content)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A repository with one commit."""
    return repo(tmp_path, {"test.txt": "original"})


def test_a_backup_is_a_tag_until_it_is_cleaned_up(git_repo: Path) -> None:
    tag = create_backup_point(git_repo)
    assert tag is not None
    assert re.fullmatch(r"aegis-backup-\d+", tag)
    assert git(git_repo, "tag").split() == [tag]

    cleanup_backup_tag(git_repo, tag)
    assert git(git_repo, "tag") == ""
    cleanup_backup_tag(git_repo, tag)  # one that is gone is no error


def test_there_is_no_backup_outside_a_repository(tmp_path: Path) -> None:
    assert create_backup_point(tmp_path) is None


def test_a_rollback_brings_the_files_back(git_repo: Path) -> None:
    tag = create_backup_point(git_repo)
    assert tag is not None
    _commit(git_repo, "modified")

    done = rollback_to_backup(git_repo, tag)
    assert done == (True, f"Successfully rolled back to {tag}")
    assert (git_repo / "test.txt").read_text() == "original"


def test_a_rollback_to_no_backup_says_it_failed(git_repo: Path) -> None:
    success, message = rollback_to_backup(git_repo, "nonexistent-tag")
    assert success is False
    assert re.match("Rollback failed: .*nonexistent-tag", message)


@pytest.mark.parametrize(
    ("files", "found"),
    [
        ({"test.txt": "normal content"}, []),
        (
            {
                "test.txt.rej": "rejected content\nline 2\nline 3",
                "app/core/config.py.rej": "rejected changes",
            },
            [
                ("app/core/config.py", ".rej", "1 lines in conflict file"),
                ("test.txt", ".rej", "3 lines in conflict file"),
            ],
        ),
        # #1016: the 3-way merge leaves markers in the file, not a .rej.
        (
            {"app/config.py": f"x = 1\n{MARKED}{MARKED}", "clean.py": "ok = True\n"},
            [("app/config.py", "", "2 conflict blocks (<<<<<<< markers)")],
        ),
        # Not the project's own text.
        (
            {
                ".git/ORIG_HEAD": MARKED,
                ".venv/lib/m.py": MARKED,
                "img.png": f"PNG\x00\n{MARKED}",
            },
            [],
        ),
    ],
)
def test_the_conflicts_found(
    tmp_path: Path, files: dict[str, str], found: list[tuple[str, str, str]]
) -> None:
    write_tree(tmp_path, files)
    conflicts = sorted(analyze_conflict_files(tmp_path), key=lambda c: c["original"])
    assert [(c["original"], c["path"], c["summary"]) for c in conflicts] == [
        (original, original + suffix, summary) for original, suffix, summary in found
    ]


def test_a_pyproject_the_merge_broke_is_a_conflict(tmp_path: Path) -> None:
    """The same table twice, with no marker to say so."""
    table = '[tool.djlint]\nprofile = "a"\n'
    (tmp_path / "pyproject.toml").write_text(table * 2)
    conflicts = analyze_conflict_files(tmp_path)
    assert [(c["original"], c["kind"]) for c in conflicts] == [
        ("pyproject.toml", "toml")
    ]
    report = format_conflict_report(conflicts)
    assert "Broken TOML: not valid TOML after merge: " in report


def test_the_report_says_what_to_do_with_each_conflict(tmp_path: Path) -> None:
    (tmp_path / "a.py.rej").write_text("-x\n+y\n")
    (tmp_path / "b.py").write_text(MARKED)
    conflicts = analyze_conflict_files(tmp_path)
    assert conflict_lines(conflicts) == "      - a.py\n      - b.py"

    report = format_conflict_report(conflicts)
    for text in (
        "Conflicts detected - manual resolution required\n",
        "  a.py\n     Rejected changes: a.py.rej\n     Details: 2 lines in conflict",
        "  b.py\n     Inline conflict markers: 1 conflict blocks (<<<<<<< markers)\n",
        "Resolution steps:\n",
        "Run: aegis update --finish\n",
        "'git diff'",
        # #1134: markers are where both sides changed the same lines, so
        # keeping one side throws the project's own change away.
        "'<<<<<<< your project' is your code, '>>>>>>> new template' is the",
        "both are usually needed",
    ):
        assert text in report
    assert not re.search("keep the (left|right) side", report, re.IGNORECASE)


def test_without_conflicts_there_is_no_report() -> None:
    assert format_conflict_report([]) == ""


@pytest.mark.parametrize(
    ("commits", "changelog"),
    [
        ([], "No changes"),
        # A commit with no hash has nothing to link to.
        ([("", "Some change")], "Other Changes:\n  • Some change"),
        (
            [
                ("aaa1111", "Update documentation"),
                ("bbb2222", "fix: Fix a bug"),
                ("ccc3333", "feat: Add new feature"),
                ("ddd4444", "feature: Another feature"),
                ("eee5555", "breaking: Remove deprecated API"),
            ],
            f"""\
Breaking Changes:
  • breaking: Remove deprecated API ([eee5555]({REPO}/commit/eee5555))

New Features:
  • feat: Add new feature ([ccc3333]({REPO}/commit/ccc3333))
  • feature: Another feature ([ddd4444]({REPO}/commit/ddd4444))

Bug Fixes:
  • fix: Fix a bug ([bbb2222]({REPO}/commit/bbb2222))

Other Changes:
  • Update documentation ([aaa1111]({REPO}/commit/aaa1111))""",
        ),
    ],
)
def test_commits_are_listed_by_what_they_change(
    commits: list[tuple[str, str]], changelog: str
) -> None:
    assert _format_commits_as_changelog(commits, REPO) == changelog


def test_github_compares_with_main_for_head(monkeypatch: pytest.MonkeyPatch) -> None:
    commit = {"sha": "abc1234def", "commit": {"message": "fix: A bug\n\nWhy."}}
    asked = answer_urlopen(monkeypatch, URLOPEN, {"commits": [commit]})
    changelog = _get_changelog_from_github("v0.1.0", "HEAD")
    assert changelog.startswith("Bug Fixes:\n  • fix: A bug ([abc1234](")
    repo = "https://api.github.com/repos/lbedner/aegis-stack"
    assert asked == [f"{repo}/compare/v0.1.0...main"]


def test_without_github_the_changelog_is_a_link(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer_urlopen(monkeypatch, URLOPEN, URLError("offline"))
    assert _get_changelog_from_github("v0.1.0", "HEAD") == (
        "Changelog not available: <urlopen error offline>\n"
        "View changes: https://github.com/lbedner/aegis-stack/compare/v0.1.0...main"
    )


def test_versions_are_the_tags_newest_first(git_repo: Path) -> None:
    assert get_available_versions(git_repo) == []
    assert get_latest_version(git_repo) is None

    released, early = ["0.10.0", "0.2.0"], ["0.11.0-rc1", "0.11.0-alpha.1"]
    for version in released + early:
        git(git_repo, "tag", f"v{version}")
    assert get_available_versions(git_repo) == released
    assert get_latest_version(git_repo) == "0.10.0"
    assert (
        get_available_versions(git_repo, include_prereleases=True) == early + released
    )
