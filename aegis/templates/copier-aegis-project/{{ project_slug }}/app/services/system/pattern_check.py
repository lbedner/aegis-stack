"""``patterns check``: the findings a change brings, against the known debt
in ``.patterns-baseline.json`` (``check``).

Each place a finding shows (one ``path:line`` of its evidence) is known by
its rule, its part, its file and the text on that line, not the line's
number: code added above known debt does not make it new. A function's
finding shows on its ``def``, whose text a rename changes: there a known
entry of the same rule, part and file whose text is gone stands for it.
``update`` rewrites the known ones under their text now. Illiana gives
the verdict, last: blocked when a new place breaks a rule that holds a
change (an enforced or a gated one, ``Finding.blocking``), else clear.
The exit code is 0 unless ``strict`` and blocked.
Under GitHub Actions each new place is a workflow command, which GitHub
shows on the pull request's diff; with ``GITHUB_STEP_SUMMARY`` set, what
the change touches and its new findings are written there too; with
``PATTERNS_FOUND`` set, the new places are written to that file as JSON,
each with the key the baseline knows it by, for a reviewer to place."""

from collections import Counter
from collections.abc import Iterable, Mapping
import json
from pathlib import Path
from typing import Any, NamedTuple

from app.core.source_index import Index, module_name
from app.core.workflow_command import workflow_command
from app.services.system.errors.fingerprint import digest
from app.services.system.pattern_findings import DEFINES, Finding, place, text_at

BASELINE = ".patterns-baseline.json"
# The gated rules a baseline that does not say its rules was checked against.
GATED_BEFORE = (
    "async.off-the-loop",
    "service.returns-model",
    "service.takes-session",
    "task.fan-out",
)


class Spot(NamedTuple):
    """One place a finding shows, and what it is known by."""

    finding: Finding
    path: str
    line: int
    key: str
    defines: bool = False  # its line a ``def`` or ``class``: renamed in place

    @property
    def at(self) -> str:
        """``path:line``."""
        return f"{self.path}:{self.line}"


def check(
    found: Iterable[Finding],
    index: Index,
    *,
    rules: Iterable[str] = (),
    touched: str = "",
    strict: bool = False,
    update: bool = False,
    env: Mapping[str, str] | None = None,
) -> tuple[str, int]:
    """What to print and the exit code. ``update`` writes the baseline:
    every place when there is none, else only the known ones still there,
    and those of a rule it was not checked against (``_heard``), unless
    enforced; with them ``rules``, the ones it is checked against now."""
    env, baseline = env or {}, index.root / BASELINE
    here, kept = _spots(found, index), _baseline(index)
    fresh = _fresh(here, kept, index)
    if update:
        keep = Counter(s.key for s in here)
        if kept:
            heard = _heard(kept)
            keep -= Counter(
                s.key for s in fresh if s.finding.blocking or s.finding.check in heard
            )
        body = {
            "tool": "patterns",
            "rules": sorted(rules),
            "known": sorted(keep.elements()),
        }
        baseline.write_text(json.dumps(body, indent=2) + "\n")
        return f"{BASELINE}: {keep.total()} known", 0
    blocked = sum(s.finding.blocking for s in fresh)
    lines = [
        _annotation(s) if env.get("GITHUB_ACTIONS") else f"{s.at}: {_line(s)}"
        for s in fresh
    ]
    lines.append(_verdict(blocked, len(fresh) - blocked, _known(kept).total()))
    if into := env.get("PATTERNS_FOUND"):
        _write_found(fresh, Path(into))
    if summary := env.get("GITHUB_STEP_SUMMARY"):
        rows = [f"- {_weight(s)} `{s.at}` {_line(s)}" for s in fresh]
        heading = f"### Illiana: {'blocked' if blocked else 'clear'}"
        with open(summary, "a") as out:
            head = [touched] if touched else []
            out.write("\n".join([*head, heading, "", *rows, ""]))
    return "\n".join(lines), int(strict and blocked > 0)


def _write_found(fresh: list[Spot], into: Path) -> None:
    """The new places as JSON: where, the rule and what it says, whether
    it blocks, and the key the baseline knows it by."""
    found = [
        {
            "path": s.path,
            "line": s.line,
            "check": s.finding.check,
            "subject": s.finding.subject,
            "title": s.finding.title,
            "why": s.finding.why,
            "action": s.finding.action,
            "blocking": s.finding.blocking,
            "key": s.key,
        }
        for s in fresh
    ]
    into.write_text(json.dumps({"found": found}, indent=2) + "\n")


def _weight(spot: Spot) -> str:
    return "**Blocks**" if spot.finding.blocking else "Advisory"


def _verdict(blocked: int, advisory: int, known: int) -> str:
    """Illiana's verdict on the new places, with the known debt beside it."""
    tail = f"{advisory} advisory; {known} known in {BASELINE}"
    if not blocked:
        return f"Illiana: clear. {tail}"
    return f"Illiana: blocked. {breaks(blocked)} a rule that holds a change; {tail}"


def breaks(blocked: int) -> str:
    """How many new places break a rule that holds a change, as said."""
    return "1 new place breaks" if blocked == 1 else f"{blocked} new places break"


def new_spots(found: Iterable[Finding], index: Index) -> list[Spot]:
    """The places ``found`` shows that the baseline does not know. Those of
    a gated rule it was not checked against hold no change: they are the
    project's debt, come to light with the rule."""
    return _fresh(_spots(found, index), _baseline(index), index)


Baseline = dict[str, Any]  # the file as written; empty where there is none


def _fresh(here: list[Spot], kept: Baseline, index: Index) -> list[Spot]:
    fresh = _new(here, _known(kept), index)
    heard = _heard(kept)
    return [
        spot
        if not kept or spot.finding.check in heard
        else spot._replace(finding=spot.finding.model_copy(update={"gated": False}))
        for spot in fresh
    ]


def _baseline(index: Index) -> Baseline:
    path = index.root / BASELINE
    return json.loads(path.read_text()) if path.exists() else {}


def _known(kept: Baseline) -> Counter[str]:
    return Counter(kept.get("known", []))


def _heard(kept: Baseline) -> set[str]:
    """The rules the baseline was checked against, by name; one written
    before it said so, those it holds something of and those gated then."""
    said = kept.get("rules", GATED_BEFORE)
    return {key.partition(" ")[0] for key in _known(kept)} | {*said}


def _spots(found: Iterable[Finding], index: Index) -> list[Spot]:
    placed = []
    for f in found:
        for path, line in map(place, f.evidence):
            said = text_at(index, path, line)
            key = f"{f.check} {f.subject} {path} {_said(said)}"
            defines = said.startswith(DEFINES)
            placed.append(Spot(f, path, line, key, defines))
    return placed


def _said(text: str) -> str:
    """A line's text, as a key ends with it."""
    return digest([text])[:12]


def _new(here: list[Spot], before: Counter[str], index: Index) -> list[Spot]:
    """The spots ``before`` does not know: by key, then a definition by a
    known entry of its rule, part and file whose text is gone (the same
    function renamed: a rename changes its line, not its debt)."""
    left, fresh = Counter(before), []
    for spot in here:
        if left[spot.key]:
            left[spot.key] -= 1
        else:
            fresh.append(spot)
    return [s for s in fresh if not (s.defines and _renamed(s, left, index))]


def _renamed(spot: Spot, left: Counter[str], index: Index) -> bool:
    """Whether a known entry still left stands for ``spot``: its rule,
    part and file the same, and its own line gone (still there, it was
    fixed). It is used up."""
    where = spot.key.rpartition(" ")[0]
    known = [k for k, n in left.items() if n and k.rpartition(" ")[0] == where]
    if not known:
        return False
    module = index.get(module_name(spot.path))
    there = {_said(line.strip()) for line in module.lines} if module else set()
    same = next((k for k in known if k.rpartition(" ")[2] not in there), None)
    if same is not None:
        left[same] -= 1
    return same is not None


def _line(spot: Spot) -> str:
    f = spot.finding
    said = f.title if f.action == f.title else f"{f.title}: {f.action}"
    return f"{f.check} ({f.subject}) {said}"


def _annotation(spot: Spot) -> str:
    f = spot.finding
    level = "error" if f.blocking else "warning"
    said = f"{f.check}: {f.why} {f.action}"
    return workflow_command(level, spot.path, spot.line, f"Illiana: {f.title}", said)
