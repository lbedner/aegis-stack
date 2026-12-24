"""This suite's weak tests: the ones that repeat another, or pass whether or
not the code works. The rules are a generated project's own
(``app/core/source_tests.py`` in the template, read by its ``patterns``
command), so both suites are held to the same ones. It is advice: a weak
test never fails it.

    python scripts/weak_tests.py                  # every one
    python scripts/weak_tests.py --since HEAD^1   # those a change adds

Run from the repository's root. Under GitHub Actions each is a warning on
its line of the pull request.
"""

import argparse
import os
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

TEMPLATE = Path(__file__).parents[1] / (
    "aegis/templates/copier-aegis-project/{{ project_slug }}"
)
sys.path.insert(0, str(TEMPLATE))

from app.core.source_tests import (  # noqa: E402  # ty: ignore[unresolved-import]
    ADVICE,
    TEST_FILES,
    Case,
    Weak,
    cases,
)
from app.core.workflow_command import (  # noqa: E402  # ty: ignore[unresolved-import]
    workflow_command,
)


class Found(NamedTuple):
    path: str
    line: int
    weak: Weak


def _git(*args: str) -> str | None:
    """What ``git`` says; None where it has no answer (a file not there)."""
    done = subprocess.run(["git", *args], capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def _files(since: str | None) -> list[str]:
    if since is None:
        return sorted(str(p) for p in Path("tests").rglob(TEST_FILES))
    changed = _git("diff", "--name-only", since, "--", "tests")
    if changed is None:
        raise SystemExit(f"git has no {since} to compare with")
    return [p for p in changed.splitlines() if Path(p).match(TEST_FILES)]


def _known(path: str, since: str | None) -> Counter[tuple[str, Weak]]:
    """How often each test of ``path`` was already weak, and in what way."""
    before = _git("show", f"{since}:{path}") if since else None
    return Counter((c.name, w) for c in cases(before or "") for w, _ in c.weak)


def _new(path: str, read: list[Case], since: str | None) -> Iterator[Found]:
    known = _known(path, since)
    for case in read:
        for weak, line in case.weak:
            if known[case.name, weak]:
                known[case.name, weak] -= 1
            else:
                yield Found(path, line, weak)


def _said(found: Found) -> str:
    advice = ADVICE[found.weak]
    if os.environ.get("GITHUB_ACTIONS"):
        said = f"{found.weak}: {advice.why} {advice.action}."
        return workflow_command("warning", found.path, found.line, advice.title, said)
    return f"{found.path}:{found.line}: {found.weak} {advice.title}: {advice.action}"


def main() -> None:
    parser = argparse.ArgumentParser(description="List this suite's weak tests.")
    parser.add_argument("--since", help="only those added since this commit")
    since = parser.parse_args().since
    found, total = [], 0
    for path in filter(os.path.exists, _files(since)):
        read = cases(Path(path).read_text())
        total += len(read)
        found += _new(path, read, since)
    for each in found:
        print(_said(each))
    counted = Counter(f.weak for f in found).most_common()
    kinds = ", ".join(f"{n} {weak}" for weak, n in counted)
    print(f"{len(found)} weak of {total} tests" + (f": {kinds}" if kinds else ""))


if __name__ == "__main__":
    main()
