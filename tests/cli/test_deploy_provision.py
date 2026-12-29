"""``aegis deploy-provision`` and ``aegis deploy-destroy``: a server bought,
set up, deployed to, and given back.

No call reaches a real cloud or DNS provider (``tests/_provision.py``). What
each is asked: ``test_provision_clients.py``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from typer.testing import CliRunner

from aegis.__main__ import app
from aegis.commands import deploy_provision as cmd
from aegis.commands.deploy_agent import _protocol as agent_protocol
from aegis.core.provision import (
    cloudflare,
    digitalocean,
    hetzner,
    porkbun,
    registry,
)
from tests._provision import (
    CF,
    DO_TOKEN,
    HCLOUD,
    IP,
    PK,
    PUBKEY,
    SK,
    FakeAPI,
    cloudflare_routes,
    digitalocean_routes,
    hetzner_routes,
    porkbun_routes,
)
from tests.cli.test_utils import strip_ansi_codes

RUNNER = CliRunner()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "my_app"\n')
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "server-setup.sh").write_text("#!/bin/bash\necho hi\n")
    (tmp_path / "id.pub").write_text(PUBKEY + "\n")
    return tmp_path


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """What is done to the server once it is up, in order."""
    steps: list[tuple[str, Any]] = []

    def deploy_command(*, project_path: str, backup: bool, **_: Any) -> None:
        assert not backup, "the first deploy has nothing to roll back to"
        steps.append(("deploy", project_path))

    monkeypatch.setattr(cmd, "enable_tls", lambda *args: steps.append(("tls", args)))
    monkeypatch.setattr(cmd, "deploy_command", deploy_command)
    return steps


@pytest.fixture
def apis(
    monkeypatch: pytest.MonkeyPatch, steps: list[tuple[str, Any]]
) -> dict[str, FakeAPI]:
    """Each cloud and DNS provider, a server that is up at once, and
    ``steps`` in place of what is then done to it."""
    fakes = {
        hetzner.API_URL: FakeAPI(hetzner_routes()),
        digitalocean.API_URL: FakeAPI(digitalocean_routes()),
        cloudflare.API_URL: FakeAPI(cloudflare_routes()),
        porkbun.API_URL: FakeAPI(porkbun_routes()),
    }
    monkeypatch.setattr(registry, "json_requester", lambda base, *_a, **_k: fakes[base])
    monkeypatch.setattr(cmd, "json_requester", lambda base, *_a, **_k: fakes[base])
    monkeypatch.setattr(cmd, "wait_until", lambda check, *_a, **_k: check())
    monkeypatch.setattr(cmd, "wait_for_host_key", lambda _ip: True)
    monkeypatch.setattr(cmd, "wait_for_dns", lambda _h, _ip: True)
    monkeypatch.setattr(cmd, "_cloud_init_ok", lambda _ip: True)
    monkeypatch.setenv("HCLOUD_TOKEN", HCLOUD)
    monkeypatch.setenv("DIGITALOCEAN_TOKEN", DO_TOKEN)
    for name in ("CLOUDFLARE_API_TOKEN", "PORKBUN_API_KEY", "PORKBUN_SECRET_KEY"):
        monkeypatch.delenv(name, raising=False)
    return fakes


EMAIL = "ops@example.org"


def _provision(
    project: Path,
    *extra: str,
    input: str = "y\n",
    email: str | None = EMAIL,
    key: bool = True,
) -> Any:
    args = ["deploy-provision", "--project-path", str(project), *extra]
    args += ["--ssh-key", str(project / "id.pub")] if key else []
    args += ["--email", email] if email else []
    return RUNNER.invoke(app, args, input=input)


def _destroy(project: Path, *extra: str, input: str | None = None) -> Any:
    args = ["deploy-destroy", "--project-path", str(project), *extra]
    return RUNNER.invoke(app, args, input=input)


def _stopped(project: Path, monkeypatch: pytest.MonkeyPatch, *extra: str) -> None:
    """Provisioned as far as a server that did not answer SSH, and kept: what
    a resume starts from. The next time it answers."""
    monkeypatch.setattr(cmd, "wait_for_host_key", lambda _ip: False)
    _provision(project, *extra, input="y\nn\n")
    monkeypatch.setattr(cmd, "wait_for_host_key", lambda _ip: True)


def _sqlite(project: Path) -> None:
    (project / ".copier-answers.yml").write_text(
        "include_database: true\ndatabase_engine: sqlite\n"
    )


def _deploy_yml(project: Path) -> dict[str, Any]:
    return yaml.safe_load((project / ".aegis" / "deploy.yml").read_text())


def test_provision_and_destroy_help() -> None:
    result = RUNNER.invoke(app, ["deploy-provision", "--help"])
    assert result.exit_code == 0
    # CI's console renders option names in colour, splitting "--provider"
    # with escape codes; read the text the user sees.
    assert "--provider" in strip_ansi_codes(result.output)
    result = RUNNER.invoke(app, ["deploy-destroy", "--help"])
    assert result.exit_code == 0
    assert "--confirm" in strip_ansi_codes(result.output)


@pytest.mark.parametrize(
    ("flags", "token"),
    [
        ([], "HCLOUD_TOKEN"),
        (["--provider", "digitalocean"], "DIGITALOCEAN_TOKEN"),
        (["--domain", "app.example.com"], "CLOUDFLARE_API_TOKEN"),
    ],
)
def test_a_token_that_is_not_there_is_named_before_anything_is_made(
    project: Path,
    apis: dict[str, FakeAPI],
    monkeypatch: pytest.MonkeyPatch,
    flags: list[str],
    token: str,
) -> None:
    monkeypatch.delenv(token, raising=False)
    result = _provision(project, *flags)
    assert (result.exit_code, token in result.output) == (1, True), result.output
    assert not apis[hetzner.API_URL].calls + apis[digitalocean.API_URL].calls


def test_provision_rejects_unknown_provider(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    result = _provision(project, "--provider", "linode")
    assert result.exit_code != 0
    assert not apis[hetzner.API_URL].calls


def test_provision_happy_path_sslip(
    project: Path, apis: dict[str, FakeAPI], steps: list[tuple[str, Any]]
) -> None:
    result = _provision(project)
    assert result.exit_code == 0, result.output
    assert "4.15" in result.output
    assert HCLOUD not in result.output
    config = _deploy_yml(project)
    assert config["server"] == {"host": IP, "user": "root", "path": "/opt/my_app"}
    assert config["domain"] == "203-0-113-7.sslip.io"
    assert config["acme_email"] == EMAIL  # stamped on the server at each deploy
    assert "admin_ip_allowlist" not in config
    record = config["provision"]
    assert record["provider"] == "hetzner"
    assert record["server_id"] == 42
    assert record["region"] == "nbg1"
    assert record["size"] == "cx23"
    assert record["ssh_key_id"] == 11
    assert record["status"] == "ready"
    body = next(
        c[2] for c in apis[hetzner.API_URL].calls if c[:2] == ("POST", "/servers")
    )
    assert body is not None and "echo hi" in body["user_data"]
    assert body["name"] == "my-app"
    assert steps[-1] == ("deploy", str(project))


def test_provision_declined_price_creates_nothing(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    result = _provision(project, input="n\n")
    assert result.exit_code == 0
    assert not apis[hetzner.API_URL].called("POST", "/servers")
    assert not (project / ".aegis" / "deploy.yml").exists()


def test_provision_with_domain_creates_cloudflare_record(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", CF)
    result = _provision(project, "--domain", "app.example.com")
    assert result.exit_code == 0, result.output
    assert CF not in result.output
    config = _deploy_yml(project)
    assert config["domain"] == "app.example.com"
    dns = {"provider": "cloudflare", "zone_id": "zone1", "record_id": "rec1"}
    assert config["provision"]["dns"] == dns


def test_provision_with_domain_and_porkbun_keys_makes_the_record_there(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The DNS provider is the one whose keys are set (``--dns`` picks
    another); the record says which, so destroy deletes it there."""
    monkeypatch.setenv("PORKBUN_API_KEY", PK)
    monkeypatch.setenv("PORKBUN_SECRET_KEY", SK)
    result = _provision(project, "--domain", "app.example.com")
    assert result.exit_code == 0, result.output
    assert PK not in result.output and SK not in result.output
    dns = {"provider": "porkbun", "zone_id": "example.com", "record_id": "123"}
    assert _deploy_yml(project)["provision"]["dns"] == dns
    result = _destroy(project, "--confirm", "my-app")
    assert result.exit_code == 0, result.output
    assert apis[porkbun.API_URL].called("POST", "/dns/delete/example.com/123")


def test_failure_after_create_records_server_and_keeps_it_when_declined(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cmd, "wait_for_host_key", lambda _ip: False)
    result = _provision(project, input="y\nn\n")
    assert result.exit_code == 1
    assert "42" in result.output and IP in result.output
    record = _deploy_yml(project)["provision"]
    assert record["server_id"] == 42
    assert record["status"] == "provisioning"
    assert not apis[hetzner.API_URL].called("DELETE", "/servers/42")


def test_failure_after_create_deletes_when_accepted(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cmd, "_cloud_init_ok", lambda _ip: False)
    result = _provision(project, input="y\ny\n")
    assert result.exit_code == 1
    hz = apis[hetzner.API_URL]
    assert hz.called("DELETE", "/servers/42")
    assert hz.called("DELETE", "/ssh_keys/11")
    assert _deploy_yml(project)["provision"]["status"] == "destroyed"


def test_unexpected_error_after_create_still_offers_cleanup(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(_ip: str) -> bool:
        raise OSError("ssh-keyscan missing")

    monkeypatch.setattr(cmd, "wait_for_host_key", boom)
    result = _provision(project, input="y\ny\n")
    assert isinstance(result.exception, OSError)
    assert apis[hetzner.API_URL].called("DELETE", "/servers/42")


def test_rerun_resumes_without_creating_a_second_server(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    _stopped(project, monkeypatch)
    hz = apis[hetzner.API_URL]
    hz.calls.clear()
    result = _provision(project, input="")
    assert result.exit_code == 0, result.output
    assert not hz.called("POST", "/servers")
    assert _deploy_yml(project)["provision"]["status"] == "ready"


def test_why_it_stopped_is_kept_in_the_record_until_resumed(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job saying why is gone in hours; the record is not."""
    _stopped(project, monkeypatch)
    assert "SSH" in _deploy_yml(project)["provision"]["error"]
    assert _resume(project).exit_code == 0
    assert "error" not in _deploy_yml(project)["provision"]


def test_ready_only_once_the_first_deploy_has_gone_up(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A first deploy that fails leaves it part way, to resume, not a ready
    server with nothing serving on it."""

    def fails(**kw: Any) -> None:
        raise typer.Exit(1)

    monkeypatch.setattr(cmd, "deploy_command", fails)
    _provision(project, input="y\nn\n")
    record = _deploy_yml(project)["provision"]
    assert record["status"] == "provisioning"
    assert "deploy" in record["error"]
    monkeypatch.setattr(cmd, "deploy_command", lambda **kw: None)
    hz = apis[hetzner.API_URL]
    hz.calls.clear()
    assert _resume(project).exit_code == 0
    assert not hz.called("POST", "/servers")
    assert _deploy_yml(project)["provision"]["status"] == "ready"


def test_a_resume_needs_nothing_but_the_record(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Overseer's Resume asks for nothing else: the cloud, the DNS
    provider (its name not made yet) and the data come from the record."""
    _sqlite(project)
    monkeypatch.setenv("PORKBUN_API_KEY", PK)
    monkeypatch.setenv("PORKBUN_SECRET_KEY", SK)
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", CF)  # never picked over the record's
    first = ["--provider", "digitalocean", "--domain", "app.example.com"]
    _stopped(project, monkeypatch, *first, "--dns", "porkbun", "--data", "local")
    uploaded: list[Any] = []
    monkeypatch.setattr(cmd, "upload_db", lambda *args: uploaded.append(args))
    monkeypatch.setenv(agent_protocol.PROTOCOL["progress_env"], "provision")
    do = apis[digitalocean.API_URL]
    do.calls.clear()
    result = _resume(project)
    assert result.exit_code == 0, result.output
    assert do.calls and not do.called("POST", "/droplets")
    assert apis[porkbun.API_URL].called("POST", "/dns/create/example.com")
    assert not apis[cloudflare.API_URL].calls
    assert uploaded
    assert _progress(result.output)[-1]["at"] == "data"


def _resume(project: Path, *extra: str) -> Any:
    """As the Overseer's Resume runs it (the protocol's command)."""
    command = agent_protocol.PROTOCOL["actions"]["resume"]["command"]
    args = [*command, "--project-path", str(project), "--ssh-key"]
    return RUNNER.invoke(app, [*args, str(project / "id.pub"), *extra])


@pytest.mark.parametrize("before", ["nothing", "destroyed"])
def test_a_resume_with_nothing_stopped_never_buys_a_server(
    project: Path,
    apis: dict[str, FakeAPI],
    monkeypatch: pytest.MonkeyPatch,
    before: str,
) -> None:
    """A Resume queued behind a Delete (or with no provision at all) would
    otherwise be a new provision at the default size: refused instead."""
    if before == "destroyed":
        _stopped(project, monkeypatch)
        _destroy(project, "--confirm", "my-app")
        assert _deploy_yml(project)["provision"]["status"] == "destroyed"
    apis[hetzner.API_URL].calls.clear()
    result = _resume(project, "--email", EMAIL)  # all a new one would need
    assert result.exit_code == 1
    assert not apis[hetzner.API_URL].called("POST", "/servers")


def test_a_resume_brings_the_data_when_asked_then(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One first asked without it: ``--data`` on the resume adds the step."""
    _sqlite(project)
    _stopped(project, monkeypatch)
    uploaded: list[Any] = []
    monkeypatch.setattr(cmd, "upload_db", lambda *args: uploaded.append(args))
    monkeypatch.setenv(agent_protocol.PROTOCOL["progress_env"], "provision")
    result = _resume(project, "--data", "local")
    assert result.exit_code == 0, result.output
    assert uploaded
    assert {tuple(p["steps"]) for p in _progress(result.output)} == {
        tuple(agent_protocol.PROVISION_STEPS)
    }


def test_provision_refuses_when_already_ready(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    _provision(project)
    apis[hetzner.API_URL].calls.clear()
    result = _provision(project)
    assert result.exit_code == 1
    assert not apis[hetzner.API_URL].calls


def test_provision_refuses_an_open_env_before_buying_anything(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    """The deploy at its end would refuse it anyway: refused first, no
    server is bought only to sit there unconfigured."""
    (project / ".env").write_text("APP_ENV=dev\nAUTH_ENABLED=false\n")
    result = _provision(project)
    assert result.exit_code == 1
    assert "AUTH_ENABLED" in strip_ansi_codes(result.output)
    assert not apis[hetzner.API_URL].calls


def test_bringing_data_refuses_a_project_without_sqlite_before_buying(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    result = _provision(project, "--data", "local")
    assert result.exit_code == 1
    assert "SQLite" in strip_ansi_codes(result.output)
    assert not apis[hetzner.API_URL].calls


def test_bringing_data_uploads_it_after_the_first_deploy(
    project: Path,
    apis: dict[str, FakeAPI],
    steps: list[tuple[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _sqlite(project)
    monkeypatch.setattr(cmd, "upload_db", lambda *args: steps.append(("upload", args)))
    result = _provision(project, "--data", "local")
    assert result.exit_code == 0, result.output
    assert steps[-2:] == [
        ("deploy", str(project)),
        ("upload", (project, {"host": IP, "user": "root", "path": "/opt/my_app"})),
    ]


def _progress(output: str) -> list[dict[str, Any]]:
    found = map(agent_protocol.read_progress, output.splitlines())
    return [p for p in found if p is not None]


def test_for_the_agent_each_step_is_marked_as_it_starts(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    _sqlite(project)
    monkeypatch.setattr(cmd, "upload_db", lambda *args: None)
    monkeypatch.setenv(agent_protocol.PROTOCOL["progress_env"], "provision")
    result = _provision(project, "--data", "local")
    assert result.exit_code == 0, result.output
    plan = list(agent_protocol.PROVISION_STEPS)
    assert _progress(result.output) == [{"steps": plan, "at": key} for key in plan]


def test_without_data_there_is_no_data_step_and_in_a_terminal_no_marks(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(agent_protocol.PROTOCOL["progress_env"], "provision")
    marked = _provision(project).output
    assert {tuple(p["steps"]) for p in _progress(marked)} == {
        ("server", "boot", "dns", "deploy")
    }
    monkeypatch.delenv(agent_protocol.PROTOCOL["progress_env"])
    (project / ".aegis" / "deploy.yml").unlink()
    assert _progress(_provision(project).output) == []


def test_destroy_requires_typed_name(project: Path, apis: dict[str, FakeAPI]) -> None:
    _provision(project)
    result = _destroy(project, input="nope\n")
    assert result.exit_code == 1
    assert not apis[hetzner.API_URL].called("DELETE", "/servers/42")
    assert _deploy_yml(project)["provision"]["status"] == "ready"


def test_destroy_deletes_server_dns_and_key(
    project: Path, apis: dict[str, FakeAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", CF)
    _provision(project, "--domain", "app.example.com")
    result = _destroy(project, input="my-app\n")
    assert result.exit_code == 0, result.output
    assert apis[hetzner.API_URL].called("DELETE", "/servers/42")
    assert apis[hetzner.API_URL].called("DELETE", "/ssh_keys/11")
    assert apis[cloudflare.API_URL].called("DELETE", "/zones/zone1/dns_records/rec1")
    assert _deploy_yml(project)["provision"]["status"] == "destroyed"


def test_destroy_takes_the_name_as_an_option_without_asking(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    """``--confirm`` is the typed name, for a run with nobody at the prompt
    (the Overseer's deploy agent); it must still match."""
    _provision(project)
    result = _destroy(project, "--confirm", "nope")
    assert result.exit_code == 1
    assert not apis[hetzner.API_URL].called("DELETE", "/servers/42")
    result = _destroy(project, "--confirm", "my-app")
    assert result.exit_code == 0, result.output
    assert apis[hetzner.API_URL].called("DELETE", "/servers/42")


def test_destroy_without_record_fails(project: Path, apis: dict[str, FakeAPI]) -> None:
    result = _destroy(project)
    assert result.exit_code == 1
    assert not apis[hetzner.API_URL].calls


def _home_with_keys(tmp_path: Path, *names: str) -> Path:
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    for name in names:
        (home / ".ssh" / name).write_text(PUBKEY + "\n")
    return home


@pytest.mark.parametrize("held_by", ["a file", "the ssh-agent"])
def test_without_ssh_key_the_one_this_machine_has_is_used(
    project: Path,
    apis: dict[str, FakeAPI],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    held_by: str,
) -> None:
    """An RSA one where that is all there is; for the deploy agent, which has
    no key files, the ssh-agent's."""
    files = ["id_rsa.pub"] if held_by == "a file" else []
    monkeypatch.setenv("HOME", str(_home_with_keys(tmp_path, *files)))
    monkeypatch.setattr(cmd, "_agent_key", lambda: None if files else PUBKEY)

    result = _provision(project, key=False)

    assert result.exit_code == 0, result.output
    [body] = [
        body
        for *request, body in apis[hetzner.API_URL].calls
        if request == ["POST", "/ssh_keys"]
    ]
    assert body is not None and body["public_key"] == PUBKEY


def test_without_any_ssh_key_it_says_what_it_looked_for(
    project: Path,
    apis: dict[str, FakeAPI],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HOME", str(_home_with_keys(tmp_path)))
    monkeypatch.setattr(cmd, "_agent_key", lambda: None)

    result = _provision(project, key=False, email=None)

    assert result.exit_code == 1
    assert "id_ed25519.pub" in result.output and "id_rsa.pub" in result.output
    assert "--ssh-key" in result.output
    assert not apis[hetzner.API_URL].calls


def test_provision_turns_tls_on_for_the_name_before_deploying(
    project: Path, apis: dict[str, FakeAPI], steps: list[tuple[str, Any]]
) -> None:
    """A default project has no TLS at all; the name it gets must have it."""
    result = _provision(project)

    assert result.exit_code == 0, result.output
    assert steps == [
        ("tls", (project, "203-0-113-7.sslip.io", EMAIL)),
        ("deploy", str(project)),
    ]


@pytest.mark.parametrize(("tls", "rendered"), [(True, False), (False, True)])
def test_a_project_that_reads_its_name_from_the_env_is_not_re_rendered(
    project: Path,
    apis: dict[str, FakeAPI],
    steps: list[tuple[str, Any]],
    tls: bool,
    rendered: bool,
) -> None:
    """Its production compose takes the host from ``DOMAIN``, which the
    deploy stamps into the server's .env: with HTTPS already on, its files
    are left as they are; without, HTTPS is still rendered in."""
    rule = "traefik.http.routers.webserver.rule=Host(`${DOMAIN}`)"
    (project / "docker-compose.prod.yml").write_text(f'labels: ["{rule}"]\n')
    (project / ".copier-answers.yml").write_text(
        f"author_email: me@real.dev\ningress_tls: {str(tls).lower()}\n"
    )
    result = _provision(project)
    assert result.exit_code == 0, result.output
    tls_steps = [step for step in steps if step[0] == "tls"]
    assert bool(tls_steps) is rendered


def test_a_record_from_before_its_provider_was_named_is_cloudflares() -> None:
    """The one rule the CLI and the Overseer read a provision record by."""
    assert agent_protocol.record_dns_provider({"dns": {"zone_id": "z"}}) == "cloudflare"
    made = {"dns": {"provider": "porkbun"}}
    assert agent_protocol.record_dns_provider(made) == "porkbun"
    assert agent_protocol.record_dns_provider({}) is None


def test_without_an_email_nothing_is_created(
    project: Path, apis: dict[str, FakeAPI]
) -> None:
    """Let's Encrypt refuses the generated placeholder address."""
    result = _provision(project, email=None)

    assert result.exit_code == 1
    assert "--email" in result.output
    assert not apis[hetzner.API_URL].calls


def test_the_project_email_is_used_when_it_is_real(
    project: Path, apis: dict[str, FakeAPI], steps: list[tuple[str, Any]]
) -> None:
    (project / ".copier-answers.yml").write_text("author_email: me@real.dev\n")
    result = _provision(project, email=None)

    assert result.exit_code == 0, result.output
    tls = [step for step in steps if step[0] == "tls"]
    assert tls[0][1][2] == "me@real.dev"


# ---------------------------------------------------------------------------
# DigitalOcean through the seam
# ---------------------------------------------------------------------------


def test_provider_digitalocean_uses_its_client_token_and_defaults(
    project: Path,
    apis: dict[str, FakeAPI],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HCLOUD_TOKEN")
    result = _provision(project, "--provider", "digitalocean")
    assert result.exit_code == 0, result.output
    assert "12.00" in result.output and "DigitalOcean" in result.output
    assert DO_TOKEN not in result.output and HCLOUD not in result.output
    assert not apis[hetzner.API_URL].calls
    record = _deploy_yml(project)["provision"]
    assert record["provider"] == "digitalocean"
    assert (record["size"], record["region"]) == ("s-1vcpu-2gb", "tor1")
    assert (record["server_id"], record["ipv4"]) == (77, IP)
    assert (record["ssh_key_id"], record["firewall_id"]) == (21, "fw-1")
    assert _deploy_yml(project)["server"]["host"] == IP


def test_failure_after_the_firewall_lists_and_deletes_it(
    project: Path,
    apis: dict[str, FakeAPI],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cmd, "wait_for_host_key", lambda _ip: False)
    result = _provision(project, "--provider", "digitalocean", input="y\ny\n")
    assert result.exit_code == 1
    assert "fw-1" in result.output
    do = apis[digitalocean.API_URL]
    for path in ("/firewalls/fw-1", "/droplets/77", "/account/keys/21"):
        assert do.called("DELETE", path)
    assert _deploy_yml(project)["provision"]["status"] == "destroyed"


def test_destroy_picks_the_client_from_the_record(
    project: Path,
    apis: dict[str, FakeAPI],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _provision(project, "--provider", "digitalocean")
    monkeypatch.delenv("HCLOUD_TOKEN")
    result = _destroy(project, input="my-app\n")
    assert result.exit_code == 0, result.output
    do = apis[digitalocean.API_URL]
    for path in ("/firewalls/fw-1", "/droplets/77", "/account/keys/21"):
        assert do.called("DELETE", path)
    assert not apis[hetzner.API_URL].calls
