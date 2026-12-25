"""The test pattern: the project's own tests, a file at a time, each weak
one flagged for judgement and never holding a change."""

import os
from pathlib import Path

import pytest

from app.core import source_index
from app.services.system import pattern_check, pattern_findings, patterns
from app.services.system.testing_patterns import TEST, created_at, suites
from tests._files import write_tree
from tests._suites import CREATES, serve

SOUND = '''
def test_a_month_adds_up(ledger):
    """What came in, less what went out."""
    ledger.add(5)
    ledger.add(-2)
    assert ledger.total == 3
'''
WEAK = """
@pytest.mark.slow
def test_health(client):
    answer = client.get("/health")
    assert answer.status_code in [200, 503]
"""


def _report(root: Path) -> patterns.Report:
    write_tree(
        root,
        {
            "tests/api/test_health.py": WEAK,
            "tests/services/test_ledger.py": SOUND,
            "tests/services/_ledger.py": "def ledger(): ...",
            "app/test_page.py": WEAK,
        },
    )
    return patterns.report(TEST, root)


def test_a_file_of_tests_is_an_instance(tmp_path: Path) -> None:
    """Its helpers and the app's own code are not."""
    report = _report(tmp_path)

    assert {i.label: i.findings for i in report.instances} == {
        "api/test_health.py": ["one-outcome"],
        "services/test_ledger.py": [],
    }


def test_a_test_gone_once_listed_is_left_out(tmp_path: Path) -> None:
    """A checkout under way, or a link to nothing: the rest still show."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_gone.py").symlink_to(tmp_path / "nowhere.py")

    assert len(_report(tmp_path).instances) == 2


def test_the_example_is_one_sound_test(tmp_path: Path) -> None:
    """An agent copies it, so it is a test's own lines, not its file's."""
    report = _report(tmp_path)

    assert report.canonical
    assert patterns.source(TEST.function(report.canonical.target)) == (
        SOUND.strip(),
        "tests/services/test_ledger.py",
    )


def test_a_weak_test_is_flagged_and_holds_nothing(tmp_path: Path) -> None:
    """Its line is said where a change shows it, and even ``strict`` passes."""
    found = pattern_findings.findings(_report(tmp_path))

    said, code = pattern_check.check(found, source_index.at(tmp_path), strict=True)

    assert "tests/api/test_health.py:5: test.one-outcome" in said
    assert code == 0


def test_the_map_never_waits_on_the_tests() -> None:
    """They are read when asked for: more source than the app itself."""
    assert TEST.key in patterns.installed_patterns()
    assert TEST.key not in patterns.own_reports()


HANDS = """
class Reads:
    def test_reads_back(self): ...

class Creates(Reads):
    def test_refuses(self): ...
    def helper(self): ...
"""
HANDED = """
import unittest
from tests._creates import Creates

class TestNotes(Creates):
    path = "/notes"

class TestPages(Creates):
    def test_refuses(self): ...

class TestOld(unittest.TestCase):
    def test_it(self): ...
"""


def _names(root: Path) -> list[tuple[str, str]]:
    ((_, suite),) = suites(root)
    return [(case.name, case.base) for case in suite.cases]


def test_a_class_has_the_tests_its_bases_hand_it(tmp_path: Path) -> None:
    """Where they are written, however far up; one it overrides is its own,
    and a library's base says nothing."""
    write_tree(tmp_path, {"tests/_creates.py": HANDS, "tests/test_notes.py": HANDED})

    assert _names(tmp_path) == [
        ("TestNotes.test_refuses", "Creates"),
        ("TestNotes.test_reads_back", "Reads"),
        ("TestPages.test_reads_back", "Reads"),
        ("TestPages.test_refuses", ""),
        ("TestOld.test_it", ""),
    ]


SPECS = """
from tests._creates import Creates
from app.core.paths import API

NOTES = f"{API}/notes"

class TestNotes(Creates):
    path = NOTES

class TestPinned(TestNotes):
    needs = {}

class TestSame(Creates):
    path = TestPinned.path

class TestTags(Creates):
    path = API + "/tags"

class TestOwn(Creates):
    path = "/api/v1/own"
    def test_reads_back(self): ...

class TestBuilt(Creates):
    path = made_up()

class TestPlain:
    path = "/api/v1/plain"
    def test_it(self): ...
"""


def test_the_paths_creates_classes_are_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """However the path is written, and its own or a base's. One left with
    none of the tests ``Creates`` hands out is not one."""
    files = {
        "tests/_creates.py": CREATES,
        "app/core/paths.py": 'API = "/api/v1"\n',
        "tests/test_notes.py": SPECS,
    }
    serve(monkeypatch, tmp_path, files)

    assert created_at() == ["/api/v1/notes"] * 3 + ["/api/v1/tags"]


def test_a_base_is_read_again_once_edited(tmp_path: Path) -> None:
    """Though no file of the tests it hands out changed."""
    write_tree(tmp_path, {"tests/_creates.py": HANDS, "tests/test_notes.py": HANDED})
    before = _names(tmp_path)

    base = tmp_path / "tests/_creates.py"
    base.write_text(HANDS + "    def test_more(self): ...\n")
    os.utime(base, (1, 1))

    assert len(_names(tmp_path)) == len(before) + 2
