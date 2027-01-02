"""A release's changelog section, from its pull requests' own lines
(``scripts/changelog_cut.py``)."""

import json
from pathlib import Path

import pytest

from scripts import changelog_cut as cut
from tests._git import git

TEMPLATE = Path(__file__).parents[2] / ".github" / "pull_request_template.md"
LOG = """# Changelog

## [Unreleased]

### Fixed

- **An old line.** Written in the file (#1).

## [0.1.0] - 2026-01-01

### Added

- The start.
"""


def _body(said: str) -> str:
    return f"Fixes #7\n\n## Changelog\n\n{said}\n\n## How you tested it\n\nBy hand."


@pytest.mark.parametrize(
    ("said", "lines"),
    [
        ("Fixed: A tag stays whole.", [("Fixed", "A tag stays whole.")]),
        ("**Added:** A page.", [("Added", "A page.")]),
        ("- fixed: One.\n- Added: Two.", [("Fixed", "One."), ("Added", "Two.")]),
        ("### Fixed\n\n- **One.** More.", [("Fixed", "**One.** More.")]),
        ("Fixed: One line\nthat wraps.", [("Fixed", "One line that wraps.")]),
        ("No kind given.", [(None, "No kind given.")]),
        ("none", []),
        ("None: only tests changed.", []),
        ("None of the pages load twice.", [(None, "None of the pages load twice.")]),
        ("<!-- what to write -->", None),
    ],
)
def test_a_description_gives_its_lines(
    said: str, lines: list[tuple[str | None, str]] | None
) -> None:
    assert cut.lines_of(_body(said).replace("\n", "\r\n")) == lines


def test_a_description_with_no_such_heading_gives_none() -> None:
    assert cut.lines_of("Fixes #7\n\nThe changelog is not touched.") is None


def test_the_template_as_it_comes_is_no_line() -> None:
    assert "## Changelog" in TEMPLATE.read_text()
    assert cut.lines_of(TEMPLATE.read_text()) is None


@pytest.mark.parametrize(
    ("title", "line"),
    [
        ("fix(web): keep the tag", ("Fixed", "Keep the tag")),
        ("feat: a page", ("Added", "A page")),
        ("Reach the cache one way", ("Changed", "Reach the cache one way")),
    ],
)
def test_a_title_stands_in_for_a_missing_line(
    title: str, line: tuple[str, str]
) -> None:
    assert cut.from_title(title) == line


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("A tag stays whole.", "- A tag stays whole (#9)."),
        ("A tag stays whole (#7).", "- A tag stays whole (#7, #9)."),
        ("A tag stays whole (#9)", "- A tag stays whole (#9)."),
    ],
)
def test_a_line_names_its_pull_request_once(text: str, said: str) -> None:
    assert cut.entry(text, 9) == said


def test_a_cut_moves_what_is_there_and_adds_what_merged() -> None:
    added = [("Fixed", "- New fix (#9)."), ("Added", "- New page (#8).")]
    log = cut.write(LOG, "0.2.0", "2026-02-02", added)
    assert log.startswith(
        """# Changelog

## [Unreleased]

## [0.2.0] - 2026-02-02

### Added

- New page (#8).

### Fixed

- **An old line.** Written in the file (#1).
- New fix (#9).

## [0.1.0] - 2026-01-01
"""
    )
    assert log.endswith("- The start.\n")


def test_a_second_cut_joins_the_section_the_first_wrote() -> None:
    once = cut.write(LOG, "0.2.0", "2026-02-02", [("Fixed", "- New fix (#9).")])
    twice = cut.write(once, "0.2.0", "2026-02-03", [("Fixed", "- Late fix (#10).")])
    assert twice.count("## [0.2.0]") == 1
    assert "## [0.2.0] - 2026-02-03" in twice
    assert "- New fix (#9).\n- Late fix (#10).\n" in twice


def _merge(repo: Path, number: int) -> None:
    git(repo, "commit", "-q", "--allow-empty", "-m", f"Merge pull request #{number}")
    git(repo, "update-ref", "refs/remotes/origin/main", "main")


@pytest.fixture
def released(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose last release was merged after #2, which landed while
    its branch was open."""
    (tmp_path / "CHANGELOG.md").write_text(LOG)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "Merge pull request #1")
    git(tmp_path, "checkout", "-qb", "release")
    (tmp_path / "CHANGELOG.md").write_text(LOG + "\n")
    git(tmp_path, "commit", "-qam", "Release 0.1.0")
    git(tmp_path, "checkout", "-q", "main")
    _merge(tmp_path, 2)
    git(tmp_path, "merge", "-q", "release", "-m", "Merge pull request #10")
    git(tmp_path, "tag", "v0.1.0")
    git(tmp_path, "update-ref", "refs/remotes/origin/main", "main")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _pulls(monkeypatch: pytest.MonkeyPatch, **said: str) -> None:
    """GitHub's answer: each pull request (``p3``) and its description."""
    pulls = [
        {"number": int(name[1:]), "title": f"fix: pull {name[1:]}", "body": body}
        for name, body in {"p10": "", **said}.items()
    ]
    monkeypatch.setattr(cut, "_gh", lambda *args: json.dumps(pulls))


def test_a_cut_reads_what_merged_since_the_last_one(
    released: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """What merged while the last release was open included, and main merged
    into the release branch; cut again, it adds nothing twice."""
    log = released / "CHANGELOG.md"
    git(released, "checkout", "-qb", "next")
    git(released, "checkout", "-q", "main")
    for number in (3, 4, 5):
        _merge(released, number)
    git(released, "checkout", "-q", "next")
    git(released, "commit", "-q", "--allow-empty", "-m", "Release 0.2.0")
    git(released, "merge", "-q", "main", "-m", "Merge main")
    _pulls(
        monkeypatch,
        p2=_body("Fixed: Two."),
        p3=_body("Fixed: Three, after #4."),
        p4="Nothing said",
        p5=_body("none"),
    )

    cut.main("0.2.0")
    first = log.read_text()
    cut.main("0.2.0")

    assert "- Two (#2).\n- Three, after #4 (#3).\n- Pull 4 (#4).\n\n" in first
    assert log.read_text() == first
    assert capsys.readouterr().out.count("#4 fix: pull 4") == 1


@pytest.mark.parametrize(
    ("said", "there"),
    [("Nothing said", []), (_body("Fixed: Said too."), ["- Said too (#3)."])],
)
def test_one_that_wrote_in_the_file_adds_only_what_it_says(
    released: Path, monkeypatch: pytest.MonkeyPatch, said: str, there: list[str]
) -> None:
    log = released / "CHANGELOG.md"
    log.write_text(log.read_text().replace("(#1).\n", "(#1).\n- By hand.\n"))
    git(released, "add", ".")
    _merge(released, 3)
    _pulls(monkeypatch, p2=_body("none"), p3=said)

    cut.main("0.2.0")

    section = log.read_text().split("## [0.1.0]")[0].split("- By hand.\n")[1]
    assert section.split("\n")[:-2] == there


def test_a_mention_of_a_pull_request_is_not_its_line() -> None:
    pulls = {3: {"title": "Three", "body": _body("Fixed: Three.")}}
    added, _ = cut.changes([3], pulls, "- Four, after #3 (#4).", set())
    assert added == [("Fixed", "- Three (#3).")]


def test_a_pull_request_github_does_not_return_stops_the_cut() -> None:
    with pytest.raises(SystemExit, match="#3"):
        cut.changes([3], {}, "", set())
