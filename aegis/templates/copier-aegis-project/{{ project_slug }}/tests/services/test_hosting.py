"""Where the app runs and where it can (``hosting``): the cloud a server is
on, from that cloud's own metadata service, read once per process; where
this project deploys to, from ``aegis deploy-provision``'s record; and the
providers ``aegis`` knows, with what it can do on each."""

from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.services.system import hosting

HETZNER = """\
availability-zone: fsn1-dc14
hostname: my-app
instance-id: 48211907
public-ipv4: 203.0.113.7
region: eu-central
"""
DROPLET = {
    "droplet_id": 512,
    "region": "nyc3",
    "interfaces": {"public": [{"ipv4": {"ip_address": "198.51.100.4"}}]},
}
EC2 = {
    "instanceId": "i-0abc",
    "instanceType": "t3.small",
    "region": "us-east-1",
    "availabilityZone": "us-east-1a",
}


def _cloud(answers: dict[str, httpx.Response]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        return answers.get(f"{request.method} {request.url.path}", httpx.Response(404))

    return httpx.MockTransport(handle)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hosting, "_running", None)


@pytest.mark.parametrize(
    ("answers", "key", "facts", "console"),
    [
        (
            {"GET /hetzner/v1/metadata": httpx.Response(200, text=HETZNER)},
            "hetzner",
            {"Location": "fsn1-dc14", "Server": "48211907", "IP": "203.0.113.7"},
            "https://console.hetzner.cloud/",
        ),
        (
            {"GET /metadata/v1.json": httpx.Response(200, json=DROPLET)},
            "digitalocean",
            {"Location": "nyc3", "Server": "512", "IP": "198.51.100.4"},
            "https://cloud.digitalocean.com/droplets/512",
        ),
        (
            {
                "PUT /latest/api/token": httpx.Response(200, text="token"),
                "GET /latest/dynamic/instance-identity/document": httpx.Response(
                    200, json=EC2
                ),
            },
            "aws",
            {"Location": "us-east-1a", "Server": "i-0abc", "Type": "t3.small"},
            "https://us-east-1.console.aws.amazon.com/ec2/home?region=us-east-1"
            "#InstanceDetails:instanceId=i-0abc",
        ),
    ],
    ids=["hetzner", "droplet", "ec2"],
)
async def test_a_clouds_server_says_which_and_links_to_it(
    answers: dict[str, httpx.Response], key: str, facts: dict[str, str], console: str
) -> None:
    found = await hosting.running_on(transport=_cloud(answers))

    assert (found["key"], dict(found["facts"])) == (key, facts)
    assert found["console"] == console


@pytest.mark.parametrize(
    ("build", "name"), [("dev", "Local"), ("abc1234", "Self-hosted")]
)
async def test_no_cloud_is_local_or_self_hosted(
    monkeypatch: pytest.MonkeyPatch, build: str, name: str
) -> None:
    monkeypatch.setattr(settings, "BUILD_ID", build)
    found = await hosting.running_on(transport=_cloud({}))
    assert (found["key"], found["name"]) == (None, name)


@pytest.mark.parametrize(
    ("build", "mark", "facts"),
    [
        ("dev", hosting.mark("archlinux.org"), [("OS", "Arch Linux")]),
        ("abc1234", None, []),  # a server is not the machine that deployed it
    ],
)
async def test_only_local_wears_the_host_os_mark(
    monkeypatch: pytest.MonkeyPatch,
    build: str,
    mark: str | None,
    facts: list[tuple[str, str]],
) -> None:
    """``make serve`` names the machine's OS (the container only knows
    Linux): Local wears its mark, and says which."""
    monkeypatch.setattr(settings, "BUILD_ID", build)
    monkeypatch.setenv("HOST_OS", "Arch Linux")
    monkeypatch.setenv("HOST_OS_URL", "https://archlinux.org/")

    found = await hosting.running_on(transport=_cloud({}))

    assert (found["logo"], found["facts"]) == (mark, facts)


async def test_it_asks_once_per_process() -> None:
    asked: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(404)

    await hosting.running_on(transport=httpx.MockTransport(handle))
    probes = len(asked)
    await hosting.running_on(transport=httpx.MockTransport(handle))
    assert probes and len(asked) == probes


def test_where_it_deploys_to_comes_from_the_provision_record(tmp_path: Path) -> None:
    config = tmp_path / "deploy.yml"
    config.write_text(
        "server:\n  host: 203.0.113.7\n  user: root\n"
        "provision:\n  provider: hetzner\n  server_id: 48211907\n"
        "  region: fsn1\n  size: cx22\n  domain: app.example.org\n  ipv4: 203.0.113.7\n"
    )
    found = hosting.deploys_to(config)
    assert found is not None and found["key"] == "hetzner"
    assert dict(found["facts"]) == {
        "Location": "fsn1",
        "Size": "cx22",
        "Server": "48211907",
        "Domain": "app.example.org",
        "IP": "203.0.113.7",
    }
    assert hosting.deploys_to(tmp_path / "missing.yml") is None


def test_a_server_named_without_provisioning_is_where_it_deploys_to(
    tmp_path: Path,
) -> None:
    """``aegis deploy-init --host`` names a server and records no provider:
    it is the place, by its address."""
    config = tmp_path / "deploy.yml"
    config.write_text(
        "server:\n  host: 203.0.113.7\n  user: deploy\n  path: /opt/app\n"
    )
    found = hosting.deploys_to(config)
    assert found is not None
    assert (found["key"], found["name"]) == (None, "203.0.113.7")
    assert dict(found["facts"]) == {"User": "deploy", "Path": "/opt/app"}


def test_every_provider_says_what_aegis_can_do_there() -> None:
    cards = hosting.providers(current="hetzner")
    assert [c["key"] for c in cards] == ["hetzner", "digitalocean", "aws", "server"]
    hetzner = cards[0]
    assert hetzner["current"] and "Provision" in hetzner["can"]
    assert hetzner["command"] == "aegis deploy-provision --provider hetzner"
    assert hetzner["token"] == "HCLOUD_TOKEN"
    assert hetzner["logo"] == hosting.mark("hetzner.com")
    assert not cards[1]["current"] and cards[3]["logo"] is None
    droplet = cards[1]
    assert "Provision" in droplet["can"]
    assert droplet["command"] == "aegis deploy-provision --provider digitalocean"
    assert droplet["token"] == "DIGITALOCEAN_TOKEN"


def test_every_provider_with_a_domain_ships_its_mark() -> None:
    """Drawn from the app, not fetched: a page with no network has it."""
    missing = [p.key for p in hosting.PROVIDERS if p.domain and not p.logo]
    assert missing == []
    assert hosting.mark("nowhere.invalid") is None
