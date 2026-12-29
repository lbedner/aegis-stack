"""The GitHub workflow ``deploy-cd-setup`` writes, and the secrets it and
``deploy-cd-env`` push for it: a runner holds nothing else."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from typer.testing import CliRunner

from aegis import __version__
from aegis.__main__ import app
from aegis.commands import deploy as deploy_mod
from aegis.commands.deploy import _render_deploy_workflow
from aegis.config.defaults import version_to_git_tag

from ._remote import SAFE_ENV, deploy_config, done


def test_by_default_it_runs_when_asked_to_and_not_otherwise() -> None:
    out = _render_deploy_workflow(on_tag=False)
    workflow = yaml.safe_load(out)
    # YAML 1.1 reads a bare ``on:`` as True.
    assert set(workflow[True]) == {"workflow_dispatch"}
    assert "if" not in workflow["jobs"]["deploy"]
    assert "${{ secrets.DEPLOY_SSH_KEY }}" in out
    assert "${{ secrets.DEPLOY_HOST }}" in out


def test_on_tag_a_version_tag_runs_it_too() -> None:
    triggers = yaml.safe_load(_render_deploy_workflow(on_tag=True))[True]
    assert set(triggers) == {"workflow_dispatch", "push"}
    assert triggers["push"] == {"tags": ["v*"]}


def test_render_deploy_workflow_on_merge_deploys_once_ci_passes_on_main() -> None:
    """A merge deploys when CI goes green on main: never a red main, never
    a pull request's run, and the commit CI tested, not a newer one."""
    workflow = yaml.safe_load(_render_deploy_workflow(on_tag=False, on_merge=True))
    assert workflow[True]["workflow_run"] == {
        "workflows": ["CI"],
        "types": ["completed"],
        "branches": ["main"],
    }
    job = workflow["jobs"]["deploy"]
    assert job["if"] == (
        "github.event_name != 'workflow_run' || "
        "(github.event.workflow_run.conclusion == 'success' && "
        "github.event.workflow_run.event == 'push')"
    )
    checkout = job["steps"][0]
    assert checkout["with"]["ref"] == (
        "${{ github.event.workflow_run.head_sha || github.sha }}"
    )


def test_the_workflows_deploy_step_runs_a_command_deploy_accepts() -> None:
    """It once passed ``--yes``, which ``aegis deploy`` has no option for:
    every CD run failed before deploying."""
    step = _step(_render_deploy_workflow(on_tag=False), "Deploy")["run"]
    command = step.strip().splitlines()[-1].split(" aegis ", 1)[1]
    command = command.replace("$flags", "--rolling")
    result = CliRunner().invoke(app, [*command.split(), "--help"])
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    ("rolling", "flags"), [("true", "--rolling"), ("false", ""), ("", "")]
)
def test_a_deploy_from_actions_is_rolling_unless_unticked(
    rolling: str, flags: str
) -> None:
    """Run workflow has a "rolling" box, ticked by default, as a deploy by
    hand would pass ``--rolling``; a tag push deploys rolling too."""
    workflow = _render_deploy_workflow(on_tag=True)
    box = yaml.safe_load(workflow)[True]["workflow_dispatch"]["inputs"]["rolling"]
    assert box == {
        "description": "Deploy without downtime (aegis deploy --rolling)",
        "type": "boolean",
        "default": True,
    }
    step = _step(workflow, "Deploy")
    assert step["env"]["ROLLING"] == (
        "${{ github.event_name != 'workflow_dispatch' || inputs.rolling }}"
    )
    first = step["run"].strip().splitlines()[0]
    out = subprocess.run(
        # As GitHub runs a step: ``bash -e``, so an unticked box must not
        # end the script.
        ["bash", "-e", "-c", f'{first}; printf %s "$flags"'],
        env={"ROLLING": rolling, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout == flags


def _step(workflow: str, name: str) -> dict[str, Any]:
    """The workflow's step called ``name``."""
    steps = yaml.safe_load(workflow)["jobs"]["deploy"]["steps"]
    return next(s for s in steps if s.get("name") == name)


def test_the_runner_writes_the_deploy_config_it_is_given() -> None:
    """``.aegis/`` is gitignored, so a checkout has no deploy config; the
    one ``deploy-cd-setup`` pushed comes back from its secret."""
    step = _step(_render_deploy_workflow(on_tag=False), "Write the deploy config")
    assert step["env"]["DEPLOY_CONFIG"] == "${{ secrets.DEPLOY_CONFIG }}"
    assert ".aegis/deploy.yml" in step["run"]


@pytest.mark.parametrize(
    ("answers", "ref"),
    [
        ("_commit: 0f096b58ef46\n", "0f096b58ef46"),
        ("_commit: 'v0.16.1'\n", "v0.16.1"),
        ("_commit: None\n", version_to_git_tag(__version__)),
        ("project_slug: app\n", version_to_git_tag(__version__)),
    ],
)
def test_the_runner_deploys_with_the_aegis_stack_the_project_is_on(
    tmp_path: Path, answers: str, ref: str
) -> None:
    """A runner has no ``aegis`` (it is no project dependency), so the CLI
    comes from the commit ``aegis update`` last recorded, else the release
    that wrote the workflow."""
    workflow = _render_deploy_workflow(on_tag=False)
    (tmp_path / ".copier-answers.yml").write_text(answers)
    output = tmp_path / "github_output"
    subprocess.run(
        [
            "bash",
            "-c",
            _step(workflow, "Resolve the aegis-stack this project is on")["run"],
        ],
        cwd=tmp_path,
        env={"GITHUB_OUTPUT": str(output), "PATH": "/usr/bin:/bin"},
        check=True,
    )
    assert output.read_text() == f"ref={ref}\n"
    deploy = _step(workflow, "Deploy")["run"].strip().splitlines()[-1]
    assert deploy.startswith(
        "uvx --from git+https://github.com/lbedner/aegis-stack@${{ steps.aegis.outputs.ref }} aegis deploy"
    )
    assert "uv run" not in workflow and "uv sync" not in workflow
    # The CLI's Python is its own; the project's pin once broke it (3.14).
    assert "uv python install" not in workflow


@pytest.mark.parametrize("pushed", [True, False])
def test_the_runner_ships_the_env_it_is_given(tmp_path: Path, pushed: bool) -> None:
    """The env ``deploy-cd-env`` pushed comes back as ``.env.deploy``, byte
    for byte (quotes, comments and all), for ``aegis deploy`` to ship. Never
    pushed, there is no file, so the server keeps its own ``.env``."""
    env = 'SECRET_KEY="a b#c"\n# note\nexport TOKEN=x=y\n'
    step = _step(_render_deploy_workflow(on_tag=False), "Write the deploy env")
    assert step["env"]["DEPLOY_ENV"] == "${{ secrets.DEPLOY_ENV }}"
    subprocess.run(
        ["bash", "-c", step["run"]],
        cwd=tmp_path,
        env={"DEPLOY_ENV": env if pushed else "", "PATH": "/usr/bin:/bin"},
        check=True,
    )
    written = tmp_path / ".env.deploy"
    if pushed:
        assert written.read_text().rstrip("\n") == env.rstrip("\n")
    else:
        assert not written.exists()


def test_two_deploys_never_run_at_once() -> None:
    concurrency = yaml.safe_load(_render_deploy_workflow(on_tag=False))["concurrency"]
    assert concurrency == {"group": "deploy", "cancel-in-progress": False}


def _cd_project(root: Path, ci: dict[str, Any] | None, **extra: Any) -> None:
    """A project's ``.aegis/deploy.yml``, with ``ci`` as setup leaves it (or
    ``None``: setup never ran)."""
    server = {"host": "203.0.113.7", "user": "root", "path": "/opt/app"}
    if ci is not None:
        extra["ci"] = ci
    deploy_config(root, server=server, **extra)


WIRED = {"github": {"repo": "acme/app"}}


def _record_gh_pushes(monkeypatch: pytest.MonkeyPatch) -> dict[str, tuple[str, str]]:
    """Fakes the gh layer; each pushed secret's name -> (value, repo)."""
    pushed: dict[str, tuple[str, str]] = {}

    def push(name: str, value: str, repo: str) -> subprocess.CompletedProcess:
        pushed[name] = (value, repo)
        return done()

    def push_file(name: str, path: Path, repo: str) -> subprocess.CompletedProcess:
        return push(name, path.read_text(), repo)

    monkeypatch.setattr(deploy_mod, "_check_gh_cli", lambda: None)
    monkeypatch.setattr(deploy_mod, "_set_gh_secret", push)
    monkeypatch.setattr(deploy_mod, "_set_gh_secret_from_file", push_file)
    return pushed


def test_setup_pushes_the_deploy_config_it_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner deploys from the secret, so it is the file, ``ci`` block
    and all, not a copy of some of its fields."""
    _cd_project(tmp_path, None, domain="app.example.com")
    pushed = _record_gh_pushes(monkeypatch)
    monkeypatch.setattr(deploy_mod, "_list_gh_secrets", lambda repo: set())
    monkeypatch.setattr(deploy_mod, "_install_pubkey_on_server", lambda *a: done())

    deploy_mod.deploy_cd_setup_command(
        project_path=str(tmp_path),
        repo="acme/app",
        on_tag=False,
        force=False,
        dry_run=False,
        keep_key=None,
    )

    saved = (tmp_path / ".aegis" / "deploy.yml").read_text()
    assert pushed["DEPLOY_CONFIG"] == (saved, "acme/app")
    assert yaml.safe_load(saved)["ci"]["github"]["repo"] == "acme/app"
    assert {"DEPLOY_SSH_KEY", "DEPLOY_HOST", "DEPLOY_USER"} <= set(pushed)


@pytest.mark.parametrize("env_file", [None, "prod.env"])
def test_env_push_sends_the_env_file_whole_to_the_repo_setup_wired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_file: str | None
) -> None:
    """``.env.deploy`` (or the file it is pointed at), whole, as one secret
    (on stdin, never in argv), to the repo ``deploy-cd-setup`` recorded."""
    _cd_project(tmp_path, WIRED)
    (tmp_path / ".env.deploy").write_text(SAFE_ENV + "# deploy\n")
    (tmp_path / "prod.env").write_text(SAFE_ENV + "# other\n")
    (tmp_path / ".env").write_text("AUTH_ENABLED=false\n")
    pushed = _record_gh_pushes(monkeypatch)

    deploy_mod.deploy_cd_env_command(
        project_path=str(tmp_path),
        env_file=str(tmp_path / env_file) if env_file else None,
    )

    sent = (tmp_path / (env_file or ".env.deploy")).read_text()
    assert pushed == {"DEPLOY_ENV": (sent, "acme/app")}


@pytest.mark.parametrize(
    ("ci", "files"),
    [
        # The dev .env is never pushed in .env.deploy's place.
        pytest.param(WIRED, {".env": SAFE_ENV}, id="no-env-deploy"),
        pytest.param(None, {".env.deploy": SAFE_ENV}, id="setup-never-ran"),
        pytest.param({"github": None}, {".env.deploy": SAFE_ENV}, id="ci-github-null"),
        # What a deploy would refuse is refused before it reaches GitHub.
        pytest.param(WIRED, {".env.deploy": "APP_ENV=dev\n"}, id="open-env"),
    ],
)
def test_env_push_refuses_rather_than_guess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ci: dict[str, Any] | None,
    files: dict[str, str],
) -> None:
    _cd_project(tmp_path, ci)
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    pushed = _record_gh_pushes(monkeypatch)

    with pytest.raises(typer.Exit):
        deploy_mod.deploy_cd_env_command(project_path=str(tmp_path), env_file=None)

    assert pushed == {}
