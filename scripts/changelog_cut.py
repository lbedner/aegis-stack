"""Writes a release's section of ``CHANGELOG.md``: what ``[Unreleased]``
holds, and the line each pull request merged since the last one gives under
"Changelog" in its description. One that gives no line goes in under its
title and is named at the end, unless it wrote in the file itself: read the
section before it is committed.

    python scripts/changelog_cut.py <version>

It reads the descriptions through ``gh``, and ``origin/main`` as last fetched
for what merged. Run it again for the same version and it adds only what is not
there.
"""

import json
import re
import subprocess
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

LOG = Path("CHANGELOG.md")
KINDS = ("Added", "Changed", "Removed", "Fixed", "Security")
_KIND = "|".join(KINDS)
SAID = re.compile(
    r"^##[ \t]+changelog[ \t]*\n(.*?)(?=^##?[ \t]|\Z)", re.I | re.M | re.S
)
COMMENT = re.compile(r"<!--.*?-->", re.S)
HEADED = re.compile(rf"#{{3,}}\s+({_KIND})\b", re.I)
BULLET = re.compile(r"^[-*]\s+")
PREFIX = re.compile(rf"(?:\*\*)?({_KIND})(?::\*\*|\*\*:|:)\s*", re.I)
NOTHING = re.compile(r"(none|n/a)\s*([.,:;(-].*)?$", re.I)
TYPED = re.compile(r"(\w+)(?:\([^)]*\))?!?:\s+")
REFS = re.compile(r"\s*\((#\d+(?:, #\d+)*)\)$")
PULL = re.compile(r"^Merge pull request #(\d+)|\(#(\d+)\)$")

Line = tuple[str | None, str]


def lines_of(body: str) -> list[Line] | None:
    """The lines a description gives, each with its kind where it says one;
    empty when it says there are none, None when it says nothing."""
    said = SAID.search(COMMENT.sub("", body.replace("\r\n", "\n")))
    if not said or not said[1].strip():
        return None
    found: list[Line] = []
    kind: str | None = None
    fresh = True
    for row in map(str.strip, said[1].splitlines()):
        if head := HEADED.match(row):
            kind, fresh = head[1].capitalize(), True
        elif not row:
            fresh = True
        else:
            text = BULLET.sub("", row)
            own = PREFIX.match(text)
            if fresh or own or text != row:
                named = own[1].capitalize() if own else kind
                found.append((named, text[own.end() :] if own else text))
            else:
                found[-1] = (found[-1][0], f"{found[-1][1]} {row}")
            fresh = False
    return [line for line in found if not NOTHING.match(line[1])]


def from_title(title: str) -> tuple[str, str]:
    """A title as a line: ``fix:`` and ``feat:`` say its kind."""
    typed = TYPED.match(title)
    text = title[typed.end() :] if typed else title
    kinds = {"fix": "Fixed", "feat": "Added"}
    kind = kinds.get(typed[1].lower() if typed else "", "Changed")
    return kind, text[:1].upper() + text[1:]


def entry(text: str, number: int) -> str:
    """A line as the file writes it, naming its pull request once."""
    text = text.removesuffix(".")
    refs = REFS.search(text)
    named = refs[1].split(", ") if refs else []
    if f"#{number}" not in named:
        named.append(f"#{number}")
    return f"- {text[: refs.start()] if refs else text} ({', '.join(named)})."


def _sections(text: str) -> dict[str, str]:
    """A version's text by heading; what comes before the first is under ""."""
    parts = re.split(r"^### (.+)\n", text, flags=re.M)
    return dict(zip(["", *parts[1::2]], map(str.strip, parts[::2]), strict=True))


def _version(log: str, name: str) -> re.Match[str] | None:
    return re.search(
        rf"^## \[{re.escape(name)}\][^\n]*\n(.*?)(?=^## \[|\Z)", log, re.M | re.S
    )


def write(log: str, version: str, day: str, added: Sequence[tuple[str, str]]) -> str:
    """``log`` with ``[Unreleased]`` and ``added`` moved into ``version``."""
    had = _version(log, version)
    if had:
        log = log[: had.start()] + log[had.end() :]
    waiting = _version(log, "Unreleased")
    if not waiting:
        raise SystemExit("CHANGELOG.md has no [Unreleased] heading")
    blocks: dict[str, list[str]] = {}
    for section in (had, waiting):
        for kind, text in _sections(section[1] if section else "").items():
            if text:
                blocks.setdefault(kind, []).append(text)
    for kind, text in added:
        blocks.setdefault(kind, []).append(text)
    order = dict.fromkeys(["", *KINDS, *blocks])
    body = "".join(
        (f"### {kind}\n\n" if kind else "") + "\n".join(blocks[kind]) + "\n\n"
        for kind in order
        if kind in blocks
    )
    cut = f"## [Unreleased]\n\n## [{version}] - {day}\n\n{body}"
    return log[: waiting.start()] + cut + log[waiting.end() :]


def changes(
    numbers: Sequence[int],
    pulls: dict[int, dict[str, Any]],
    there: str,
    wrote: set[int],
) -> tuple[list[tuple[str, str]], list[str]]:
    """What the pull requests add to a section that holds ``there``, and the
    ones that gave no line; ``wrote`` is those that changed the file."""
    if missing := [f"#{n}" for n in numbers if n not in pulls]:
        raise SystemExit(f"GitHub did not return {', '.join(missing)}")
    added: list[tuple[str, str]] = []
    untold: list[str] = []
    for n in numbers:
        if re.search(rf"\((#\d+, )*#{n}(, #\d+)*\)\.?$", there, re.M):
            continue
        titled = from_title(pulls[n]["title"])
        lines = lines_of(pulls[n]["body"] or "")
        if lines is None:
            if n in wrote:
                continue
            untold.append(f"#{n} {pulls[n]['title']}")
            lines = [titled]
        added += [(kind or titled[0], entry(text, n)) for kind, text in lines]
    return added, untold


def _run(*command: str) -> str:
    return subprocess.run(command, check=True, stdout=subprocess.PIPE, text=True).stdout


def _gh(*args: str) -> str:
    return _run("gh", *args)


def _span() -> tuple[str, str]:
    """The stretch of main to read: from where the last release's branch left
    it, since what merged while that was open is behind the tag and in no
    section, to the newest commit this branch has."""
    end = _run("git", "merge-base", "HEAD", "origin/main").strip()
    tag = _run("git", "describe", "--tags", "--abbrev=0", end).strip()
    parents = _run("git", "rev-parse", f"{tag}^@").split()
    start = _run("git", "merge-base", *parents).strip() if parents[1:] else tag
    return start, end


def _merged(start: str, end: str, *paths: str) -> list[int]:
    """The pull requests merged between the two, oldest first; with ``paths``,
    those that changed them."""
    log = ("git", "log", "--first-parent", "--reverse", "--format=%s")
    subjects = _run(*log, f"{start}..{end}", "--", *paths).splitlines()
    return [int(m[1] or m[2]) for s in subjects if (m := PULL.search(s))]


def main(version: str) -> None:
    start, end = _span()
    numbers = _merged(start, end)
    after = _run("git", "log", "-1", "--format=%cI", start).strip()
    fields = "number,title,body"
    search = ("--state", "merged", "--limit", "1000", "--search", f"merged:>={after}")
    pulls = json.loads(_gh("pr", "list", *search, "--json", fields))
    log = LOG.read_text()
    there = _version(log, version)
    added, untold = changes(
        numbers,
        {p["number"]: p for p in pulls},
        there[1] if there else "",
        set(_merged(start, end, str(LOG))),
    )
    LOG.write_text(write(log, version, date.today().isoformat(), added))
    print(f"{LOG}: {len(added)} lines from {len(numbers)} pull requests")
    if untold:
        print("No line in the description, so its title went in:", *untold, sep="\n  ")


if __name__ == "__main__":
    main(sys.argv[1])
