"""``patterns check``: new findings against the known debt."""

import json
from pathlib import Path

import pytest

from app.core import source_index
from app.services.system.pattern_check import BASELINE, check
from app.services.system.pattern_findings import Finding
from tests._files import write_tree

STORE = "app/services/notes/store.py"
READ = "    return await session.exec(q)\n"


def _finding(*evidence: str, severity: str = "error", gated: bool = False) -> Finding:
    return Finding(
        check="parts.reads-in-queries",
        subject="service:notes",
        severity=severity,  # type: ignore[arg-type]
        gated=gated,
        title="Reads live in queries",
        why="One place, batched.",
        evidence=evidence,
        action="Move the read into queries.py.",
        fingerprint="f",
    )


def _at(root: Path) -> source_index.Index:
    return source_index.at(root)


def test_known_debt_stays_known_when_code_moves_above_it(tmp_path: Path) -> None:
    write_tree(tmp_path, {STORE: "async def all(session):\n" + READ})
    check([_finding(f"{STORE}:2")], _at(tmp_path), update=True)
    write_tree(tmp_path, {STORE: "import x\n\nasync def all(session):\n" + READ})
    out, code = check([_finding(f"{STORE}:4")], _at(tmp_path))
    assert code == 0 and STORE not in out
    write_tree(tmp_path, {STORE: "async def all(session):\n" + READ + "    q()\n"})
    out, _ = check([_finding(f"{STORE}:2", f"{STORE}:3")], _at(tmp_path))
    assert f"{STORE}:3" in out and f"{STORE}:2" not in out


def test_known_debt_on_a_function_stays_known_when_it_is_renamed(
    tmp_path: Path,
) -> None:
    """A function's finding shows on its ``def``; a rename changes that
    line's text, not the debt: the known entry in its file stands for it,
    and ``--update`` keeps it under the new text. A second one is new."""
    write_tree(tmp_path, {STORE: "async def render_memory(session=None):\n    pass\n"})
    check([_finding(f"{STORE}:1")], _at(tmp_path), update=True)
    renamed = "async def render_context(session=None):\n    pass\n"
    write_tree(tmp_path, {STORE: renamed})
    out, code = check([_finding(f"{STORE}:1")], _at(tmp_path), strict=True)
    assert code == 0 and STORE not in out
    both = [_finding(f"{STORE}:1"), _finding(f"{STORE}:3")]
    other = {STORE: renamed + "async def other(session=None):\n    pass\n"}
    write_tree(tmp_path, other)
    out, _ = check(both, _at(tmp_path))
    assert out.count(STORE) == 1  # the one debt stands for one function
    write_tree(tmp_path, {STORE: renamed})
    told = check([_finding(f"{STORE}:1")], _at(tmp_path), update=True)
    assert told == (f"{BASELINE}: 1 known", 0)
    write_tree(tmp_path, other)
    out, _ = check(both, _at(tmp_path))
    assert f"{STORE}:3" in out and f"{STORE}:1" not in out


def test_a_fixed_functions_debt_never_stands_for_a_new_one(tmp_path: Path) -> None:
    """The fixed one is still in the file, so nothing was renamed."""
    old, new = "async def old(session=None):\n", "async def new(session=None):\n"
    write_tree(tmp_path, {STORE: old + "    pass\n"})
    check([_finding(f"{STORE}:1")], _at(tmp_path), update=True)
    write_tree(tmp_path, {STORE: old + "    pass\n" + new + "    pass\n"})

    out, code = check([_finding(f"{STORE}:3")], _at(tmp_path), strict=True)

    assert code == 1 and f"{STORE}:3" in out


def test_the_baseline_only_shrinks(tmp_path: Path) -> None:
    write_tree(tmp_path, {STORE: "a = 1\nb = 2\n"})
    check([_finding(f"{STORE}:1")], _at(tmp_path), update=True)
    check([_finding(f"{STORE}:2")], _at(tmp_path), update=True)
    out, _ = check([_finding(f"{STORE}:2")], _at(tmp_path))
    assert f"{STORE}:2" in out  # never folded into the known debt


def test_advice_the_baseline_never_heard_of_is_known_debt_once(
    tmp_path: Path,
) -> None:
    """A pattern added since the baseline was written: its findings are the
    project's debt, not each change's. One that holds a change is not let in,
    where the baseline was checked against its rule."""
    write_tree(tmp_path, {STORE: "a = 1\nb = 2\nc = 3\n"})
    index = _at(tmp_path)
    advice = _finding(f"{STORE}:2", severity="warn").model_copy(
        update={"check": "test.one-table"}
    )
    held = advice.model_copy(update={"check": "async.off-the-loop", "gated": True})
    check([_finding(f"{STORE}:1")], index, update=True, rules=[held.check])
    found = [_finding(f"{STORE}:1"), advice, held]
    check(found, index, update=True, rules=[held.check])

    assert check([advice], index)[0].startswith("Illiana: clear. 0 advisory; 2 known")
    assert check([held], index, strict=True)[1] == 1
    later = advice.model_copy(update={"evidence": (f"{STORE}:2", f"{STORE}:3")})
    check([_finding(f"{STORE}:1"), later], index, update=True)
    assert f"{STORE}:3" in check([later], index)[0]


@pytest.mark.parametrize(
    ("said", "rule", "code"),
    [
        pytest.param({}, "async.off-the-loop", 1, id="older, and gated then"),
        pytest.param({}, "route.has-creates", 0, id="older than the rule"),
        pytest.param({"rules": []}, "async.off-the-loop", 0, id="not checked"),
        pytest.param({"rules": ["route.x"]}, "route.x", 1, id="checked, and clean"),
    ],
)
def test_a_gated_rule_holds_a_change_once_the_baseline_was_checked_against_it(
    said: dict[str, list[str]], rule: str, code: int, tmp_path: Path
) -> None:
    """A baseline from before it said its rules is taken to know those that
    were gated then."""
    write_tree(tmp_path, {STORE: READ})
    (tmp_path / BASELINE).write_text(json.dumps({"known": []} | said))
    found = _finding(f"{STORE}:1", severity="warn", gated=True)

    out, got = check(
        [found.model_copy(update={"check": rule})], _at(tmp_path), strict=True
    )

    assert got == code and f"{STORE}:1" in out


def test_what_a_new_gated_rule_finds_is_told_once_then_known(tmp_path: Path) -> None:
    """The change that brings the rule (an ``aegis update``, most often) finds
    the project's debt, not its own."""
    write_tree(tmp_path, {STORE: "a = 1\nb = 2\n"})
    (tmp_path / BASELINE).write_text(json.dumps({"known": [], "rules": []}))
    index, debt = _at(tmp_path), _finding(f"{STORE}:1", severity="warn", gated=True)

    check([debt], index, update=True, rules=[debt.check])

    assert check([debt], index, strict=True)[0].startswith("Illiana: clear. 0")
    later = debt.model_copy(update={"evidence": (f"{STORE}:1", f"{STORE}:2")})
    assert check([later], index, strict=True)[1] == 1


def test_advisory_unless_strict_and_strict_only_on_an_error(tmp_path: Path) -> None:
    write_tree(tmp_path, {STORE: READ})
    index = _at(tmp_path)
    assert check([_finding(f"{STORE}:1")], index)[1] == 0
    assert check([_finding(f"{STORE}:1")], index, strict=True)[1] == 1
    warn = _finding(f"{STORE}:1", severity="warn")
    assert check([warn], index, strict=True)[1] == 0


def test_a_gated_rule_blocks_a_new_place_while_its_debt_stands(
    tmp_path: Path,
) -> None:
    """Advisory on the page (a warning, its known debt allowed), yet a new
    place breaking it blocks the change under ``strict``."""
    write_tree(tmp_path, {STORE: READ + READ})
    index = _at(tmp_path)
    check([_finding(f"{STORE}:1", severity="warn", gated=True)], index, update=True)
    known = _finding(f"{STORE}:1", severity="warn", gated=True)
    assert check([known], index, strict=True)[1] == 0
    fresh = _finding(f"{STORE}:1", f"{STORE}:2", severity="warn", gated=True)
    out, code = check([fresh], index, strict=True)
    assert code == 1
    assert out.splitlines()[-1] == (
        "Illiana: blocked. 1 new place breaks a rule that holds a change; "
        f"0 advisory; 1 known in {BASELINE}"
    )


def test_each_place_is_told_then_illianas_verdict(tmp_path: Path) -> None:
    write_tree(tmp_path, {STORE: READ})
    warn = _finding(f"{STORE}:1", severity="warn")
    terse = warn.model_copy(update={"action": warn.title})  # said once
    out, _ = check([warn, terse], _at(tmp_path))
    told = f"{STORE}:1: parts.reads-in-queries (service:notes) Reads live in queries"
    assert out.splitlines() == [
        f"{told}: Move the read into queries.py.",
        told,
        f"Illiana: clear. 2 advisory; 0 known in {BASELINE}",
    ]


def test_under_github_actions_each_is_annotated_and_summarised(
    tmp_path: Path,
) -> None:
    write_tree(tmp_path, {STORE: READ})
    summary = tmp_path / "summary.md"
    env = {"GITHUB_ACTIONS": "true", "GITHUB_STEP_SUMMARY": str(summary)}
    found = [_finding(f"{STORE}:1"), _finding(f"{STORE}:1", severity="warn")]
    out, _ = check(found, _at(tmp_path), env=env, touched="### Touches\n")
    blocking, advisory = out.splitlines()[:2]
    assert advisory.startswith("::warning ")
    assert blocking == (
        f"::error file={STORE},line=1,title=Illiana%3A Reads live in queries::"
        f"{STORE}:1 parts.reads-in-queries: One place, batched. "
        "Move the read into queries.py."
    )
    touches, verdict, blocks, advises = filter(None, summary.read_text().splitlines())
    assert (touches, verdict) == ("### Touches", "### Illiana: blocked")
    assert blocks.startswith(f"- **Blocks** `{STORE}:1` parts.reads-in-queries")
    assert advises.startswith(f"- Advisory `{STORE}:1` parts.reads-in-queries")


def test_the_new_places_are_written_for_a_reviewer_keyed_as_the_baseline_knows_them(
    tmp_path: Path,
) -> None:
    """``PATTERNS_FOUND`` names a file the new places are written to, each
    with the key the baseline knows it by: what her review threads are
    keyed on (aegis-stack's ``scripts/illiana_threads.py``)."""
    write_tree(tmp_path, {STORE: READ})
    written = tmp_path / "found.json"
    found = [_finding(f"{STORE}:1"), _finding(f"{STORE}:1", severity="warn")]

    check(found, _at(tmp_path), env={"PATTERNS_FOUND": str(written)})
    check(found[:1], _at(tmp_path), update=True)
    known = json.loads((tmp_path / BASELINE).read_text())["known"]

    blocking, advisory = json.loads(written.read_text())["found"]
    assert blocking == {
        "path": STORE,
        "line": 1,
        "check": "parts.reads-in-queries",
        "subject": "service:notes",
        "title": "Reads live in queries",
        "why": "One place, batched.",
        "action": "Move the read into queries.py.",
        "blocking": True,
        "key": known[0],
    }
    # As every project's baseline has it: said otherwise, all its debt is new.
    assert known == [f"parts.reads-in-queries service:notes {STORE} 055539df4a0b"]
    assert advisory["blocking"] is False
