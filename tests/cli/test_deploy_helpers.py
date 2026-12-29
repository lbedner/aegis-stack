"""``aegis deploy`` itself: what it refuses to ship, the build it stamps, and
what it does when the new version does not come up. Its parts have files of
their own (``test_deploy_sync``, ``_rolling``, ``_backup``, ``_workflow``).
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import typer
from typer.testing import CliRunner

from aegis.__main__ import app
from aegis.commands import deploy as deploy_mod
from aegis.commands.deploy import (
    _create_backup,
    _detect_github_repo,
    _is_neon_database,
    _rollback_to_backup,
)
from tests._git import git, repo

from ._remote import SAFE_ENV, answering, deploy_config, done

SERVER = {"host": "203.0.113.7", "user": "root", "path": "/opt/my-app"}


def _project(root: Path, env: str = SAFE_ENV, **config: Any) -> Path:
    """A project set up to deploy to ``SERVER``."""
    (root / ".env").write_text(env)
    return deploy_config(root, server=SERVER, **config)


@pytest.mark.parametrize(
    ("remote", "found"),
    [
        ("git@github.com:lbedner/aegis-stack.git", "lbedner/aegis-stack"),
        ("https://github.com/lbedner/aegis-stack.git", "lbedner/aegis-stack"),
        ("https://github.com/foo/bar/", "foo/bar"),
        # A dot in the name is not where it ends.
        ("git@github.com:vercel/next.js.git", "vercel/next.js"),
        ("https://github.com/vercel/next.js.git", "vercel/next.js"),
        ("https://github.com/vercel/next.js", "vercel/next.js"),
        ("git@gitlab.com:foo/bar.git", None),
    ],
)
def test_the_github_repo_is_the_remotes(
    tmp_path: Path, remote: str, found: str | None
) -> None:
    git(tmp_path, "init", "-q")
    git(tmp_path, "remote", "add", "origin", remote)
    assert _detect_github_repo(tmp_path) == found


def test_detect_github_repo_returns_none_when_not_a_repo(tmp_path: Path) -> None:
    assert _detect_github_repo(tmp_path) is None


@pytest.mark.parametrize(("provider", "neon"), [("neon", True), ("container", False)])
def test_neon_is_read_from_the_answers(
    tmp_path: Path, provider: str, neon: bool
) -> None:
    (tmp_path / ".copier-answers.yml").write_text(
        f"database_engine: postgres\npostgres_provider: {provider}\n"
    )
    assert _is_neon_database(str(tmp_path)) is neon


def test_neon_keeps_its_own_backups(monkeypatch: pytest.MonkeyPatch) -> None:
    """It has no Postgres container here to dump, or to restore into."""
    calls = answering(monkeypatch)

    assert _create_backup("h", "u", "/srv/app", include_db=True, neon=True)
    assert _rollback_to_backup(
        "h", "u", "/srv/app", "2026-01-01_000000", neon=True, keep=[]
    )

    asked = "\n".join(calls)
    assert not [
        client
        for client in ("pg_dump", "ps postgres", "psql", "db_backup.sql")
        if client in asked
    ]


class TestDeployExec:
    """``deploy-exec`` is the scriptable sibling of ``deploy-shell``: its
    whole value is that callers stop hand-assembling the compose-file
    chain (omitting it silently drops the prod overrides) and that a
    failing remote command fails the local one."""

    @staticmethod
    def _capture(monkeypatch: pytest.MonkeyPatch, returncode: int = 0) -> dict:
        seen: dict = {}

        def fake_run(argv, *args, **kwargs):
            seen["argv"] = argv
            seen["captured"] = bool(kwargs.get("capture_output"))
            return subprocess.CompletedProcess(argv, returncode)

        monkeypatch.setattr(deploy_mod.subprocess, "run", fake_run)
        monkeypatch.setattr(
            deploy_mod,
            "_load_deploy_config",
            lambda _p: {
                "server": {"host": "h", "user": "u", "path": "/opt/app"},
            },
        )
        return seen

    def test_runs_it_in_the_prod_stack_its_output_passed_on(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen = self._capture(monkeypatch)
        deploy_mod.deploy_exec_command(
            command=["echo", "two words"], service="webserver"
        )

        remote = seen["argv"][-1]
        assert "docker-compose.yml" in remote
        assert "docker-compose.prod.yml" in remote
        assert "--profile prod" in remote
        # -T, not a TTY: output has to stay pipeable.
        assert "exec -T webserver" in remote
        assert remote.endswith("echo 'two words'")
        assert seen["captured"] is False

    def test_propagates_the_remote_exit_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without this, a failed migration would look like a success to
        ``set -e`` and to CI."""
        self._capture(monkeypatch, returncode=3)
        with pytest.raises(typer.Exit) as exc:
            deploy_mod.deploy_exec_command(command=["false"], service="webserver")
        assert exc.value.exit_code == 3

    def test_rejects_an_empty_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._capture(monkeypatch)
        with pytest.raises(typer.Exit):
            deploy_mod.deploy_exec_command(command=[], service="webserver")


# ---------------------------------------------------------------------------
# BUILD_ID: the deployed commit, stamped into the server's .env.
#
# The generated app namespaces its cached payloads by this value, so a
# deploy has to move it or new code keeps serving what the old code built
# until the TTL expires.
# ---------------------------------------------------------------------------


def test_build_id_is_the_short_commit(tmp_path: Path) -> None:
    repo(tmp_path, {"a.txt": "one"})

    short = git(tmp_path, "rev-parse", "--short", "HEAD")
    assert deploy_mod._build_id(tmp_path) == short


def test_build_id_marks_a_dirty_tree(tmp_path: Path) -> None:
    """Uncommitted changes ship code no commit describes, so that code
    gets its own namespace instead of reusing the clean commit's."""
    repo(tmp_path, {"a.txt": "one"})
    clean = deploy_mod._build_id(tmp_path)

    (tmp_path / "a.txt").write_text("two")
    dirty = deploy_mod._build_id(tmp_path)

    assert dirty != clean
    assert dirty.startswith(f"{clean}-dirty-")


def test_build_id_without_a_repo_is_not_fatal(tmp_path: Path) -> None:
    """A deploy from an exported tree still has to produce a namespace."""
    assert deploy_mod._build_id(tmp_path) == "unknown"


def test_upload_env_stamps_the_build_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo(tmp_path, {"a.txt": "one"})
    (tmp_path / ".env.deploy").write_text("FOO=bar\n")
    remote = answering(monkeypatch)
    real_run = subprocess.run

    def fake_run(cmd, *a, **k):  # type: ignore[no-untyped-def]
        # Let the git calls in ``_build_id`` run for real; stub the scp.
        if cmd and cmd[0] == "git":
            return real_run(cmd, *a, **k)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(deploy_mod.subprocess, "run", fake_run)

    build = deploy_mod._upload_env(tmp_path, "h", "u", "/opt/app")

    assert build == deploy_mod._build_id(tmp_path)
    assert len(remote) == 1
    command = remote[0]
    # Replacing, not appending, on its own line: run for real against a file
    # in tests/cli/test_deploy_record.py (the stamp's own test).
    # The host it deploys to, so the server knows its own address.
    assert command == deploy_mod._stamp_env_command(
        "/opt/app/.env",
        {"BUILD_ID": deploy_mod._build_id(tmp_path), "SERVER_HOST": "h"},
    )
    remote.clear()
    deploy_config(
        tmp_path,
        domain="app.example.com",
        acme_email="ops@example.org",
        admin_ip_allowlist="203.0.113.9/32",
    )
    deploy_mod._upload_env(tmp_path, "h", "u", "/opt/app")
    assert remote == [
        deploy_mod._stamp_env_command(
            "/opt/app/.env",
            {
                "BUILD_ID": deploy_mod._build_id(tmp_path),
                "SERVER_HOST": "h",
                "DOMAIN": "app.example.com",
                "ACME_EMAIL": "ops@example.org",
                "ADMIN_IP_ALLOWLIST": "203.0.113.9/32",
            },
        )
    ]


def test_upload_env_stamps_even_without_a_local_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server may already hold its own ``.env``; the stamp still has to
    land or that deploy serves stale payloads."""
    repo(tmp_path, {"a.txt": "one"})
    remote = answering(monkeypatch)

    deploy_mod._upload_env(tmp_path, "h", "u", "/opt/app")

    assert len(remote) == 1
    assert "BUILD_ID=" in remote[0]


# ---------------------------------------------------------------------------
# The env a deploy ships: never one that puts the app online open.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("env", "unsafe"),
    [
        (SAFE_ENV, []),
        (SAFE_ENV + "AUTH_ENABLED=true\n", []),
        (SAFE_ENV + "AUTH_ENABLED=false\n", ["AUTH_ENABLED"]),
        (SAFE_ENV + "AUTH_ENABLED=0\n", ["AUTH_ENABLED"]),
        ("APP_ENV=dev\nSECRET_KEY=k3y\n", ["APP_ENV"]),
        ("SECRET_KEY=k3y\n", ["APP_ENV"]),  # unset: the app's default, dev
        ("APP_ENV=prod\nSECRET_KEY=\n", ["SECRET_KEY"]),
        ("AUTH_ENABLED=false\n", ["AUTH_ENABLED", "APP_ENV", "SECRET_KEY"]),
    ],
)
def test_the_settings_that_would_ship_the_app_open_are_named(
    tmp_path: Path, env: str, unsafe: list[str]
) -> None:
    (tmp_path / ".copier-answers.yml").write_text("include_auth: true\n")
    (tmp_path / ".env.deploy").write_text(env)
    (tmp_path / ".env").write_text("AUTH_ENABLED=false\n")  # local, not shipped
    assert deploy_mod.unsafe_settings(tmp_path) == unsafe


def test_sign_in_off_is_only_unsafe_where_there_is_sign_in(tmp_path: Path) -> None:
    (tmp_path / ".copier-answers.yml").write_text("include_auth: false\n")
    (tmp_path / ".env.deploy").write_text(SAFE_ENV + "AUTH_ENABLED=false\n")
    assert deploy_mod.unsafe_settings(tmp_path) == []


def test_without_an_env_file_the_servers_own_is_kept(tmp_path: Path) -> None:
    assert deploy_mod.unsafe_settings(tmp_path) == []


def test_deploy_refuses_an_open_env_before_touching_the_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = answering(monkeypatch)
    _project(tmp_path, "APP_ENV=dev\nAUTH_ENABLED=false\n")

    result = CliRunner().invoke(app, ["deploy", "--project-path", str(tmp_path)])

    assert result.exit_code == 1
    assert "AUTH_ENABLED" in result.output and ".env" in result.output
    assert calls == []


# ---------------------------------------------------------------------------
# The new version does not come up: the last one comes back.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("restored", [True, False])
@pytest.mark.parametrize("fails", ["start", "health"])
@pytest.mark.parametrize(
    ("asked", "args", "rolls_back"),
    [
        ({}, [], True),
        ({"auto_rollback": True}, [], True),
        ({"auto_rollback": False}, [], False),
        ({}, ["--no-backup"], False),  # nothing to go back to
    ],
)
def test_a_version_that_does_not_come_up_is_rolled_back_unless_told_not_to(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    asked: dict[str, bool],
    args: list[str],
    rolls_back: bool,
    fails: str,
    restored: bool,
) -> None:
    """Back to the backup this deploy took, and recorded as it went."""
    _project(tmp_path, health_check=asked)
    answering(monkeypatch)
    rolled_back: list[str] = []
    recorded: list[tuple[str | None, bool]] = []

    def ssh(argv: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return done(code=int(fails == "start" and " up -d" in argv[-1]))

    def roll_back(*args: Any, **_: Any) -> bool:
        rolled_back.append(args[3])
        return restored

    monkeypatch.setattr(deploy_mod.subprocess, "run", ssh)
    monkeypatch.setattr(deploy_mod, "_check_disk_space", lambda *_: None)
    monkeypatch.setattr(deploy_mod, "_sync_tree", lambda *_: 0)
    monkeypatch.setattr(deploy_mod, "_upload_env", lambda *_: "build1")
    monkeypatch.setattr(deploy_mod, "_create_backup", lambda *_, **__: "this-deploys")
    monkeypatch.setattr(deploy_mod, "_run_health_check", lambda *_, **__: False)
    monkeypatch.setattr(deploy_mod, "_rollback_to_backup", roll_back)
    monkeypatch.setattr(
        deploy_mod,
        "_record_deploy",
        lambda *_, health, rolled_back=False, **__: recorded.append(
            (health, rolled_back)
        ),
    )

    result = CliRunner().invoke(app, ["deploy", "--project-path", str(tmp_path), *args])

    assert result.exit_code == 1, result.output
    assert rolled_back == (["this-deploys"] if rolls_back else [])
    # A stack that never started, and was not put back, has no app to tell.
    if rolls_back or fails == "health":
        assert recorded == [("failed", rolls_back and restored)]
    else:
        assert recorded == []
