"""The check on outside pull requests (``scripts/sensitive_files.py``)."""

import subprocess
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
        (T + "AGENTS.md.jinja", "what an agent reads"),
        (".agents/skills", "what an agent reads"),
        ("scripts/generate_stack.sh", "scripts and images"),
        (T + "Dockerfile.jinja", "scripts and images"),
        ("uv.lock", "dependencies"),
        (T + "pyproject.toml.jinja", "dependencies"),
        (T + "app/services/auth/domains/users/passwords.py", "auth > users"),
        (T + "app/components/backend/security/turnstile.py", "backend > security"),
        (T + "app/core/route_auth.py", "core > route_auth"),
        (T + "app/core/tokens.py", "core > tokens"),
        (T + "app/components/backend/api/deps.py.jinja", "backend > api > deps"),
        (
            T + "app/components/backend/middleware/session.py.jinja",
            "backend > middleware",
        ),
        (T + "app/components/backend/middleware/cors.py", "backend > middleware"),
        (
            T + "app/components/backend/middleware/tunnel_guard.py",
            "backend > middleware",
        ),
        (
            T + "app/components/web_frontend/overseer_access.py.jinja",
            "web_frontend > overseer_access",
        ),
        (
            T + "app/components/web_frontend/static/js/auth.js",
            "web_frontend > static > js > auth",
        ),
        (T + "app/core/credential.py", "core > credential"),
        (T + "app/core/encryption.py.jinja", "core > encryption"),
        (T + "app/core/config.py.jinja", "core > config"),
        (T + ".env.example.jinja", "the project's own files"),
        ("aegis/core/provision/hetzner.py", "aegis > core > provision"),
        ("aegis/commands/ingress.py", "aegis > commands > ingress"),
        (T + "traefik/traefik.yml.jinja", "traefik"),
        (T + "app/components/secrets/store.py", "secrets"),
        (T + "app/services/payment/service.py.jinja", "payment"),
        ("aegis/commands/deploy.py", "aegis > commands > deploy"),
        ("aegis/core/migration_generator.py", "migrations"),
        (T + "alembic/env.py.jinja", "migrations"),
        ("aegis/commands/deploy_agent.py", "aegis > commands > deploy"),
        (
            "aegis/templates/plugin_scaffold/.github/workflows/release.yml.jinja",
            "aegis > templates > plugin_scaffold > .github",
        ),
        (T + "app/services/shared/deps.py.jinja", "shared > deps"),
        (T + "app/services/change_queue/registry.py.jinja", "change_queue"),
        (
            T + "app/services/finance/adapters/providers/plaid.py",
            "finance > adapters > providers",
        ),
        (T + "app/components/mcp/http.py.jinja", "mcp"),
        (T + "app/components/backend/api/routing.py.jinja", "backend > api > routing"),
        (T + "app/core/tools.py", "core > tools"),
        (
            T + "app/components/web_frontend/templates/pages/overseer/login.html",
            "web_frontend > templates > pages > overseer > login",
        ),
        (
            T + "app/components/web_frontend/routes/partials/overseer_payment.py",
            "web_frontend > routes > partials > overseer_payment",
        ),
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
        T + "app/services/ai/models/llm/llm_deployment.py",
        T + "app/services/finance/domains/detection/transfers/payment_history.py",
        T + "app/services/system/session_calls.py",
        T + "app/components/web_frontend/overseer_payment.py",
        T + "app/components/web_frontend/overseer_auth.py",
        T
        + "app/components/web_frontend/templates/pages/overseer/secrets/_overview.html",
        T + "app/services/payment/domains/reporting/revenue.py",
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


@pytest.mark.parametrize(
    "path",
    [
        "app/services/auth/domains/users/new.py",
        "app/services/auth/domains/passkeys/new.py",
        "app/core/tokens/__init__.py",  # Python reads it before ``tokens.py``
        "app/core/tokens_minted.py",
        "app/Services/Auth/deps.py",  # the same folder on a Mac's disk
    ],
)
def test_a_new_file_in_a_place_is_found(path: str) -> None:
    assert sensitive.found([_file(T + path)])


def test_every_place_is_there() -> None:
    """One that moved away would hold nothing, and say nothing."""
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    held = {sensitive.place(path) for path in tracked}

    assert set(sensitive.PLACES) - held == set()
    assert len(sensitive.REASONS) == len(sensitive.PLACES), "two share a name"


def test_every_service_and_domain_is_decided() -> None:
    """A new one is held (``PLACES``) or said to be ordinary (``ORDINARY``)."""
    services = ROOT / T / "app/services"
    parts = [p for p in services.iterdir() if p.is_dir()]
    parts += [p for p in services.glob("*/domains/*") if p.suffix != ".pyc"]
    named = {
        "/".join(("app/services", *part.relative_to(services).parts)).split(".")[0]
        for part in parts
        if not part.name.startswith("__")
    }

    assert named - set(sensitive.PLACES) - sensitive.ORDINARY == set()
    assert sensitive.ORDINARY - named == set(), "gone"
    assert sensitive.ORDINARY.isdisjoint(sensitive.PLACES)


@pytest.mark.parametrize(
    ("old", "why"),
    [
        (".github/workflows/ci.yml", "the checks"),
        (T + "app/services/auth/domains/users/passwords.py", "auth > users"),
    ],
)
def test_a_file_moved_out_of_a_sensitive_place_is_found_by_its_old_name(
    old: str, why: str
) -> None:
    moved = _file("aegis/x.py", previous_filename=old)

    assert why in sensitive.found([moved])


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


def test_the_run_says_the_place_why_and_the_file(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = T + "app/services/auth/domains/users/deletion.py.jinja"
    github = _GitHub([_file(path)])
    _run(monkeypatch, github)

    said = capsys.readouterr().out
    assert "A maintainer reads these first: auth > users\n" in said
    assert f"auth > users: {sensitive.REASONS['auth > users']}\n\n- `{path}`" in said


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
