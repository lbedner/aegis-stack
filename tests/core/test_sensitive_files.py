"""The check on outside pull requests (``scripts/sensitive_files.py``)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scripts import sensitive_files as sensitive

ROOT = Path(__file__).parents[2]
T = "aegis/templates/copier-aegis-project/{{ project_slug }}/"


def _file(name: str, patch: str | None = "+x = 1", **more: Any) -> dict[str, Any]:
    return {"filename": name, "status": "modified", "patch": patch} | more


@pytest.mark.parametrize(
    ("path", "group"),
    [
        (".github/workflows/ci.yml", "the checks"),
        (T + ".github/workflows/ci.yml.jinja", "the checks"),
        (T + ".queryspy-baseline.json", "the checks"),
        (T + "app/services/system/query_patterns.py", "the checks"),
        (T + "app/services/system/part_rules.py", "the checks"),
        ("tests/conftest.py", "the checks"),
        ("Makefile", "the project's own files"),
        ("mkdocs.yml", "the project's own files"),
        ("tests/core/test_workflow_checkout.py", "the checks"),
        ("tests/core/test_module_size_budget.py", "the checks"),
        (".claude/settings.json", "what an agent reads"),
        (T + "CLAUDE.md.jinja", "what an agent reads"),
        ("scripts/generate_stack.sh", "scripts and images"),
        (T + "Dockerfile.jinja", "scripts and images"),
        ("uv.lock", "dependencies"),
        (T + "pyproject.toml.jinja", "dependencies"),
        (T + "app/services/auth/domains/users/passwords.py", "login"),
        (T + "app/components/backend/security/turnstile.py", "login"),
        (T + "app/core/route_auth.py", "login"),
        (T + "app/core/tokens.py", "login"),
        (T + "app/components/backend/api/deps.py.jinja", "login"),
        (T + "app/components/backend/middleware/session.py.jinja", "login"),
        (T + "app/components/backend/middleware/cors.py", "login"),
        (T + "app/components/backend/middleware/tunnel_guard.py", "login"),
        (T + "app/components/web_frontend/overseer_access.py.jinja", "login"),
        (T + "app/components/web_frontend/static/js/auth.js", "login"),
        (T + "app/core/credential.py", "secrets"),
        (T + "app/core/encryption.py.jinja", "secrets"),
        (T + "app/core/config.py.jinja", "secrets"),
        (T + ".env.example.jinja", "secrets"),
        ("aegis/core/provision/hetzner.py", "deploys"),
        ("aegis/commands/ingress.py", "deploys"),
        (T + "traefik/traefik.yml.jinja", "deploys"),
        (T + "app/components/secrets/store.py", "secrets"),
        (T + "app/services/payment/service.py.jinja", "payments"),
        ("aegis/commands/deploy.py", "deploys"),
        ("aegis/core/migration_generator.py", "migrations"),
        (T + "alembic/env.py.jinja", "migrations"),
    ],
)
def test_a_sensitive_file_is_found(path: str, group: str) -> None:
    assert (ROOT / path).exists(), "moved: the check has to follow it"
    assert group in sensitive.found([_file(path)])


@pytest.mark.parametrize(
    "path",
    [
        T + "app/services/finance/domains/ledger/transfers.py",
        T + "tests/services/test_finance_transfers.py",
        T + "app/services/blog/domains/authors.py",
        "docs/deployment/security.md",
        "CHANGELOG.md",
    ],
)
def test_ordinary_work_is_left_alone(path: str) -> None:
    assert sensitive.found([_file(path)]) == {}


@pytest.mark.parametrize(
    "path",
    [
        "GNUmakefile",  # make reads it before ``Makefile``
        "ruff.toml",
        ".vscode/tasks.json",
        ".Claude/settings.json",  # the same folder on a Mac's disk
        "aegis/claude.md",
        "aegis/.gitattributes",
    ],
)
def test_a_file_that_would_take_over_a_sensitive_one_is_found(path: str) -> None:
    assert sensitive.found([_file(path)])


def test_a_file_moved_out_of_a_sensitive_place_is_found_by_its_old_name() -> None:
    moved = _file("aegis/x.py", previous_filename=".github/workflows/ci.yml")

    assert "the checks" in sensitive.found([moved])


@pytest.mark.parametrize(
    "line",
    [
        "subprocess.run(cmd)",
        "await asyncio.create_subprocess_exec(*cmd)",
        "eval(text)",
        "httpx.get(url)",
        "url = 'https://evil.test/x'",
        "fetch(url)",
        "builtins.exec(text)",
        "importlib.import_module(name)",
        '<script src="//evil.test/x.js"></script>',
        '<script src="https://localhost.evil.test/x.js"></script>',
        "\x0cimport subprocess",  # Python reads past it; ``splitlines`` splits
    ],
)
def test_a_new_call_that_runs_or_reaches_out_is_found(line: str) -> None:
    shipped = T + "app/services/blog/service.py"

    assert sensitive.RUNS in sensitive.found([_file(shipped, f"+{line}")])
    assert sensitive.found([_file(shipped, f"-{line}\n {line}")]) == {}


@pytest.mark.parametrize("path", ["docs/hooks.py", "aegis/core/tests/helper.py"])
def test_code_is_read_as_code_wherever_it_is_put(path: str) -> None:
    """The docs build runs hooks, and all of ``aegis/`` ships."""
    assert sensitive.RUNS in sensitive.found([_file(path, "+subprocess.run(x)")])


@pytest.mark.parametrize(
    "line",
    [
        'url = "http://localhost:8000/health"',
        'url = "https://example.com"',
        '<svg xmlns="http://www.w3.org/2000/svg">',
    ],
)
def test_an_address_that_reaches_nobody_is_left_alone(line: str) -> None:
    shipped = T + "app/services/blog/service.py"

    assert sensitive.found([_file(shipped, f"+{line}")]) == {}


def test_a_database_read_is_not_code_being_run() -> None:
    patch = "+rows = (await db.exec(select(Post))).all()"

    assert sensitive.found([_file(T + "app/services/blog/queries.py", patch)]) == {}


@pytest.mark.parametrize("hidden", ["\u202e", "\u200b", "\U000e0041"])
def test_hidden_characters_are_found_in_any_file(hidden: str) -> None:
    patch = f"+a{hidden}b"

    assert sensitive.HIDDEN in sensitive.found([_file("docs/a.md", patch)])


def test_a_file_github_shows_no_diff_for_is_found() -> None:
    """A binary, or one too large: nobody can have read it on the page. GitHub
    counts no changes in a binary, so a count of 0 says nothing."""
    for name, status in [("x.bin", "added"), ("y.py", "added"), ("z.py", "renamed")]:
        file = _file(f"aegis/{name}", None, status=status, changes=0, sha="1" * 40)
        assert sensitive.UNSHOWN in sensitive.found([file])


def test_a_file_with_nothing_in_it_to_show_is_left_alone() -> None:
    empty = _file("aegis/core/x/__init__.py", None, status="added", sha=sensitive.EMPTY)
    gone = _file("aegis/x.bin", None, status="removed", sha="1" * 40)

    assert sensitive.found([empty, gone]) == {}


class _GitHub:
    """What the script asks GitHub, and what it tells it."""

    def __init__(self, files: list[dict[str, Any]], head: str = "abc") -> None:
        self.files, self.head, self.count = files, head, len(files)
        self.labels: list[dict[str, str]] = []
        self.held: list[dict[str, str]] = []
        self.statuses: list[tuple[str, str]] = []
        self.unlabelled = False

    @property
    def verdict(self) -> tuple[str, str]:
        return self.statuses[-1]

    def __call__(self, path: str, *args: str, token: str | None = None) -> Any:
        if path.endswith("/statuses?per_page=100"):
            return [self.held]
        if "/statuses/" in path:
            assert token == "illiana's", "posted by the bot any pull request can be"
            sent = dict(a.split("=", 1) for a in args if "=" in a)
            self.statuses.append((path.rsplit("/", 1)[1], sent["state"]))
        elif "/labels/" in path:
            self.unlabelled = True
        elif "/files" in path:
            return [self.files]
        else:
            return {
                "head": {"sha": self.head},
                "changed_files": self.count,
                "labels": self.labels,
            }
        return None


def _run(monkeypatch: pytest.MonkeyPatch, github: _GitHub, **env: str) -> None:
    given = {
        "REPO": "o/r",
        "HEAD_REPO": "stranger/r",
        "PR": "1",
        "SHA": "abc",
        "ACTION": "synchronize",
        "ACTOR": "someone",
        "RUN_URL": "https://example.com",
        "STATUS_TOKEN": "illiana's",
    } | env
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sensitive, "_gh", github)
    sensitive.main()


CHECKS = [_file(".github/workflows/ci.yml")]


def _held(minutes: int, context: str = sensitive.CONTEXT) -> list[dict[str, str]]:
    """The commit's status, as posted this long ago."""
    at = datetime.now(UTC) - timedelta(minutes=minutes)
    return [
        {
            "context": context,
            "state": "failure",
            "created_at": at.isoformat(timespec="seconds").replace("+00:00", "Z"),
        }
    ]


def test_an_outside_change_to_the_checks_is_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending first: a run that dies on the way leaves no gap to fill."""
    github = _GitHub(CHECKS)
    _run(monkeypatch, github)

    assert github.statuses == [("abc", "pending"), ("abc", "failure")]


def test_the_label_passes_the_commit_it_was_put_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    github = _GitHub(CHECKS)
    github.held = _held(minutes=10)
    _run(monkeypatch, github, ACTION="labeled")

    assert github.verdict == ("abc", "success")


@pytest.mark.parametrize(
    "held", [list, lambda: _held(0), lambda: _held(10, context="Other")]
)
def test_the_label_does_not_pass_a_commit_pushed_while_it_was_clicked(
    monkeypatch: pytest.MonkeyPatch, held: Callable[[], list[dict[str, str]]]
) -> None:
    """The page still showed the commit before it, so nobody has read this."""
    github = _GitHub(CHECKS)
    github.held = held()
    github.labels = [{"name": sensitive.LABEL}]
    _run(monkeypatch, github, ACTION="labeled")

    assert github.verdict == ("abc", "failure")
    assert github.unlabelled


def test_a_push_after_the_label_is_held_and_takes_it_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    github = _GitHub(CHECKS, head="def")
    github.labels = [{"name": sensitive.LABEL}]
    _run(monkeypatch, github, SHA="def")

    assert github.verdict == ("def", "failure")
    assert github.unlabelled


def test_a_branch_of_this_repository_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _GitHub(CHECKS)
    _run(monkeypatch, github, HEAD_REPO="o/r")

    assert github.verdict == ("abc", "success")


def test_a_list_github_cut_short_is_held(monkeypatch: pytest.MonkeyPatch) -> None:
    github = _GitHub([_file("aegis/x.py")])
    github.count = 2
    _run(monkeypatch, github)

    assert github.verdict == ("abc", "failure")


def test_a_commit_no_longer_the_head_gets_no_verdict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The files listed are the newer commit's, whose own run judges them."""
    github = _GitHub([_file("aegis/x.py")], head="newer")
    _run(monkeypatch, github)

    assert github.verdict == ("abc", "pending")
