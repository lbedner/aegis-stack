"""Holds an outside pull request that touches what a person reads first, for
``.github/workflows/sensitive-files.yml``: the checks, what an agent reads,
login and the rest of ``GROUPS``, and new code that runs a command or reaches
the network. A maintainer who has read it adds the label ``LABEL``.

The verdict is a status on one commit, so a push after the label is judged
again, and a label clicked as one lands does not count. That workflow runs
main's copy of this file alone, so it imports nothing of the repository's.

    python scripts/sensitive_files.py

with ``GH_TOKEN``, ``STATUS_TOKEN`` (posts the verdict), ``REPO``,
``HEAD_REPO`` (owner/name), ``PR``, ``SHA`` (the head commit), ``ACTION``,
``ACTOR`` and ``RUN_URL`` set.
"""

import json
import os
import re
import subprocess
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

CONTEXT = "Sensitive files"
LABEL = "maintainer-read"
TEMPLATE = "aegis/templates/copier-aegis-project/{{ project_slug }}/"

# CONTRIBUTING.md's "Things I always read myself", by path (a template's from
# the project's root), in any case: a Mac's disk does not tell them apart.
GROUPS = {
    "the checks": r"^\.github/|baseline|queryspy|(^|/)conftest\.py|part_rules"
    r"|(^|[/_])patterns?(_\w+)?\.py"
    r"|^tests/.*test_(ci_|\w*(budget|workflow|weak|pattern|sensitive))",
    # A file here can take over another: make reads ``GNUmakefile`` first.
    "the project's own files": r"^(?!(README|CHANGELOG|LICENSE|CONTRIBUTING)\b)[^/]+$"
    r"|(^|/)\.git\w+$|^\.(?!github/|claude/)[^/]+/",
    "what an agent reads": r"(^|/)\.claude/|(^|/)(CLAUDE|AGENTS)\.md|\.mcp\.json",
    "scripts and images": r"^scripts/|\.sh(\.jinja)?$|Dockerfile|docker-compose",
    "dependencies": r"(^|/)(pyproject\.toml|uv\.lock|package(-lock)?\.json|copier\.yml)",
    "login": r"(^|[/_])(auth|oauth|security|csrf|cors|sessions?|tokens?|login|sign_in"
    r"|turnstile)([/_.]|$)|_(guard|origin|access)\.|api/deps\.",
    "secrets": r"secret|credential|encrypt|core/config\.|(^|/)\.env",
    "payments": r"payment|stripe",
    "deploys": r"deploy|provision|ingress|traefik|(^|/)hosting",
    "migrations": r"alembic|migrat",
}
RUNS = "new code that runs a command or reaches the network"
HIDDEN = "characters you cannot see"
UNSHOWN = "files GitHub shows no diff for"

# ponytail: a list of the usual ways, which a determined author can write
# around; reading the change is what finds those.
CALLS = re.compile(
    r"subprocess|os\.system|\bpopen|shell=True|(?<![.\w])(eval|exec|__import__)\("
    r"|importlib|builtins|pickle|marshal|b64decode"
    r"|httpx|aiohttp|urlopen|\brequests\.|socket\.|\bfetch\(|WebSocket\(|sendBeacon"
    r"|(src|href|action)=[\"']//"
    r"|https?://(?!(localhost|127\.0\.0\.1|example\.(com|org|test)|www\.w3\.org)"
    r"([:/\"'\s)]|$))",
    re.IGNORECASE,
)
INVISIBLE = re.compile(
    "[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\U000e0000-\U000e007f]"
)
PROSE = re.compile(r"^docs/.*\.md$|^CHANGELOG\.md$")
TESTS = re.compile(r"^tests/")
EMPTY = "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"  # git's name for no content
# A label sooner than this after a push was clicked on the page before it.
READ_AFTER = timedelta(minutes=2)


def found(files: list[dict[str, Any]]) -> dict[str, list[str]]:
    """What a person reads first among ``files``, by why."""
    held: dict[str, list[str]] = defaultdict(list)
    for file in files:
        for why in _reasons(file):
            held[why].append(file["filename"])
    return dict(held)


def _reasons(file: dict[str, Any]) -> list[str]:
    names = [file["filename"], file.get("previous_filename") or ""]
    paths = [name.removeprefix(TEMPLATE) for name in names if name]
    patch = file.get("patch")
    added = [line for line in (patch or "").split("\n") if line.startswith("+")]
    why = [
        group
        for group, pattern in GROUPS.items()
        if any(re.search(pattern, p, re.I) and not PROSE.search(p) for p in paths)
    ]
    if any(INVISIBLE.search(line) for line in added):
        why.append(HIDDEN)
    if patch is None and file["status"] != "removed" and file.get("sha") != EMPTY:
        why.append(UNSHOWN)
    prose_or_test = PROSE.search(paths[0]) or TESTS.search(paths[0])
    if not prose_or_test and any(CALLS.search(line) for line in added):
        why.append(RUNS)
    return why


def _gh(path: str, *args: str, token: str | None = None) -> Any:
    run = subprocess.run(
        ["gh", "api", path, *args],
        env=os.environ | ({"GH_TOKEN": token} if token else {}),
        capture_output=True,
        text=True,
        check=False,
    )
    if run.returncode:
        raise SystemExit(f"gh api {path}: {run.stderr.strip()}")
    return json.loads(run.stdout) if run.stdout.strip() else None


def _say(state: str, said: str) -> None:
    env = os.environ
    _gh(
        f"repos/{env['REPO']}/statuses/{env['SHA']}",
        *("-f", f"state={state}", "-f", f"context={CONTEXT}"),
        *("-f", f"description={said[:140]}", "-f", f"target_url={env['RUN_URL']}"),
        token=env["STATUS_TOKEN"],
    )
    print(f"**{state}**: {said}")


def _was_held() -> bool:
    """Whether this commit was already held long enough to have been read."""
    env = os.environ
    path = f"repos/{env['REPO']}/commits/{env['SHA']}/statuses?per_page=100"
    return any(
        datetime.now(UTC) - datetime.fromisoformat(said["created_at"]) > READ_AFTER
        for page in _gh(path, "--paginate", "--slurp")
        for said in page
        if said["context"] == CONTEXT and said["state"] == "failure"
    )


def main() -> None:
    env = os.environ
    pull = f"repos/{env['REPO']}/pulls/{env['PR']}"
    if env["HEAD_REPO"] == env["REPO"]:
        return _say("success", "A branch of this repository")
    if env["ACTION"] == "labeled" and _was_held():
        return _say("success", f"Read by {env['ACTOR']} at {env['SHA'][:7]}")

    # A run that dies on the way leaves this, and never no status at all: the
    # pull request's own job could then pass under this name.
    _say("pending", "Reading the list of files")
    pages = _gh(f"{pull}/files?per_page=100", "--paginate", "--slurp")
    files = [file for page in pages for file in page]
    now = _gh(pull)
    if now["head"]["sha"] != env["SHA"]:
        print("A newer commit is the head; its own run judges it.")
        return None

    held = found(files)
    if len(files) < now["changed_files"]:
        held[UNSHOWN] = [f"{now['changed_files'] - len(files)} more"]
    if not held:
        return _say("success", "Nothing a person has to read first")
    if LABEL in [label["name"] for label in now["labels"]]:
        _gh(f"repos/{env['REPO']}/issues/{env['PR']}/labels/{LABEL}", "-X", "DELETE")
    _say("failure", f"A maintainer reads these first: {', '.join(held)}")
    for why, names in held.items():
        print(f"\n{why}:\n")
        # A file's name is the stranger's text: shown as code, on one line.
        print(
            *(f"- `{ascii(name)[1:-1].replace('`', '')}`" for name in names), sep="\n"
        )
    return None


if __name__ == "__main__":
    main()
