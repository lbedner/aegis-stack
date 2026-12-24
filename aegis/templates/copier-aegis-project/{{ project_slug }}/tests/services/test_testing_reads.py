"""The project's tests by the part each covers, as an agent reads them: a
part's own, and every part's counts (``system.tests``)."""

from pathlib import Path

import pytest

from app.core.aggregates import declared
from app.core.ontology import Kind, PartNode
from app.core.parts import Category
from app.core.source_tests import ADVICE, Weak
from app.services.system import testing_reads
from tests._suites import SOUND, WEAK, serve

FILES = {
    "tests/test_main.py": "import app.components.backend.main\n" + SOUND,
    "tests/test_sign_in.py": WEAK,
    "tests/test_auth_more.py": "import app.services.auth.models\n" + SOUND,
    "tests/test_any.py": SOUND,
}


def _part(kind: Kind, name: str, owner: str | None = None) -> PartNode:
    return PartNode(kind=kind, name=name, category=Category.APP, owner=owner)


AUTH = _part(Kind.SERVICE, "auth")


def test_a_parts_weak_tests_are_told_by_what_is_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each fault with why, what to do and its lines, a file named once."""
    serve(monkeypatch, tmp_path, FILES)

    found = testing_reads.of_part(AUTH)

    assert found is not None
    assert (found.files, found.tests, found.weak) == (2, 2, 1)
    advice = ADVICE[Weak.EITHER_WAY]
    (fault,) = found.faults
    assert (fault.fault, fault.action) == (advice.fault, advice.action)
    assert fault.lines == {"tests/test_sign_in.py": [3]}


def test_a_part_with_no_tests_says_none_and_a_sub_part_says_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """None is an answer; a sub-part's tests are told as its service's."""
    serve(monkeypatch, tmp_path, FILES)

    worker = testing_reads.of_part(_part(Kind.COMPONENT, "worker"))

    assert worker is not None and worker.tests == 0
    assert (
        testing_reads.of_part(_part(Kind.SERVICE, "auth.orgs", "service:auth")) is None
    )


def test_a_build_without_its_tests_claims_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An image may leave them out: that is not a part with no tests."""
    serve(monkeypatch, tmp_path, {})

    assert testing_reads.of_part(AUTH) is None


async def test_every_parts_counts_are_one_aggregate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By the id the twin knows the part by, so the next ask is its node."""
    serve(monkeypatch, tmp_path, FILES)

    found = await declared()["system.tests"].read(None, None)

    assert found.model_dump()["parts"] == {
        "service:auth": {"files": 2, "tests": 2, "weak": 1},
        "component:backend": {"files": 1, "tests": 1, "weak": 0},
        "unowned": {"files": 1, "tests": 1, "weak": 0},
    }
