"""What ``aegis deploy-provision`` asks of each cloud and DNS provider.

Every call goes through ``FakeAPI``; nothing reaches a real account. The
commands: ``test_deploy_provision.py``.
"""

import json
from dataclasses import dataclass
from typing import Any

import pytest

from aegis.core.provision import wait
from aegis.core.provision.cloudflare import CloudflareDNS
from aegis.core.provision.digitalocean import DigitalOceanClient
from aegis.core.provision.hetzner import HetznerClient
from aegis.core.provision.http import ProvisionError, json_requester, mask_token
from aegis.core.provision.porkbun import PorkbunDNS
from aegis.core.provision.provider import cloud_init_user_data, monthly_price
from aegis.core.provision.registry import FACTS, PROVIDERS
from tests._provision import (
    CF,
    HCLOUD,
    IP,
    PK,
    PUBKEY,
    SK,
    FakeAPI,
    FakePool,
    FakeResponse,
    cloudflare_routes,
    digitalocean_routes,
    fingerprint,
    hetzner_routes,
    porkbun_routes,
)

Routes = dict[tuple[str, str], Any]


@dataclass(frozen=True)
class Cloud:
    client: Any
    routes: Any
    size: str
    region: str
    price: str
    sold_in: str  # what a region it is not sold in is answered with
    server: str
    not_running: dict[str, Any]
    server_id: int
    keys: str
    key_by_fingerprint: str
    key: dict[str, Any]
    key_id: int
    deletes: tuple[tuple[str, str], ...]
    asks_for: dict[str, Any]


HETZNER = Cloud(
    client=HetznerClient,
    routes=hetzner_routes,
    size="cx23",
    region="nbg1",
    price="4.15",
    sold_in="nbg1",
    server="/servers",
    not_running={
        "server": {
            "id": 42,
            "status": "initializing",
            "public_net": {"ipv4": {"ip": IP}},
        }
    },
    server_id=42,
    keys="/ssh_keys",
    key_by_fingerprint=f"/ssh_keys?fingerprint={fingerprint()}",
    key={"ssh_keys": [{"id": 5}]},
    key_id=11,
    deletes=(("delete_server", "/servers/42"), ("delete_ssh_key", "/ssh_keys/11")),
    asks_for={
        "server_type": "cx23",
        "location": "nbg1",
        "ssh_keys": [11],
        "user_data": "#!x",
        "labels": {"managed-by": "aegis", "aegis-project": "my-app"},
    },
)
DIGITALOCEAN = Cloud(
    client=DigitalOceanClient,
    routes=digitalocean_routes,
    size="s-1vcpu-2gb",
    region="tor1",
    price="12.00",
    sold_in="tor1, fra1",
    server="/droplets",
    not_running={"droplet": {"id": 77, "status": "new", "networks": {"v4": []}}},
    server_id=77,
    keys="/account/keys",
    key_by_fingerprint=f"/account/keys/{fingerprint()}",
    key={"ssh_key": {"id": 5}},
    key_id=21,
    deletes=(
        ("delete_server", "/droplets/77"),
        ("delete_ssh_key", "/account/keys/21"),
        ("delete_firewall", "/firewalls/fw-1"),
    ),
    asks_for={
        "size": "s-1vcpu-2gb",
        "region": "tor1",
        "image": "ubuntu-24-04-x64",
        "ssh_keys": [21],
        "user_data": "#!x",
        "tags": ["managed-by-aegis", "aegis-project:my-app"],
    },
)
CLOUDS = (HETZNER, DIGITALOCEAN)
DELETES = [(cloud, *delete) for cloud in CLOUDS for delete in cloud.deletes]

each_cloud = pytest.mark.parametrize("cloud", CLOUDS, ids=["hetzner", "digitalocean"])


def _asked(cloud: Cloud, **answers: Any) -> tuple[Any, FakeAPI]:
    """Its client, and the API it asks: ``cloud``'s, with ``answers`` in place
    of its own (``GET /path``)."""
    changed: Routes = {
        (request.split()[0], request.split()[1]): answer
        for request, answer in answers.items()
    }
    api = FakeAPI(cloud.routes() | changed)
    return cloud.client(api), api


# What every cloud does ----------------------------------------------------


@each_cloud
def test_a_size_costs_what_it_does_where_it_is_sold(cloud: Cloud) -> None:
    client, _ = _asked(cloud)
    assert monthly_price(client, cloud.size, cloud.region) == cloud.price
    with pytest.raises(ProvisionError, match=cloud.sold_in):
        monthly_price(client, cloud.size, "nowhere")
    with pytest.raises(ProvisionError, match="huge"):
        monthly_price(client, "huge", cloud.region)


@each_cloud
def test_a_key_it_has_is_used_and_one_it_has_not_is_uploaded(cloud: Cloud) -> None:
    client, api = _asked(cloud, **{f"GET {cloud.key_by_fingerprint}": cloud.key})
    assert client.ensure_ssh_key("my-app", PUBKEY) == (5, False)
    assert not api.called("POST", cloud.keys)

    client, api = _asked(cloud)
    assert client.ensure_ssh_key("my-app", PUBKEY) == (cloud.key_id, True)
    body = api.calls[-1][2]
    assert body is not None and body["public_key"] == PUBKEY
    assert body["name"].startswith("aegis-my-app-")


@each_cloud
def test_a_key_it_will_not_look_up_is_not_uploaded(cloud: Cloud) -> None:
    denied = ProvisionError("denied", status=403)
    client, api = _asked(cloud, **{f"GET {cloud.key_by_fingerprint}": denied})
    with pytest.raises(ProvisionError, match="denied"):
        client.ensure_ssh_key("my-app", PUBKEY)
    assert not api.called("POST", cloud.keys)


@each_cloud
def test_a_server_is_what_was_asked_for_and_marked_as_ours(cloud: Cloud) -> None:
    client, api = _asked(cloud)
    server_id = client.create_server(
        name="my-app",
        size=cloud.size,
        region=cloud.region,
        ssh_key_id=cloud.key_id,
        user_data="#!x",
    )
    assert server_id == cloud.server_id
    method, path, body = api.calls[-1]
    assert (method, path) == ("POST", cloud.server)
    assert body is not None
    assert {key: body[key] for key in cloud.asks_for} == cloud.asks_for


@each_cloud
def test_its_address_is_known_once_it_runs(cloud: Cloud) -> None:
    client, _ = _asked(cloud)
    assert client.running_ipv4(cloud.server_id) == IP
    server = f"{cloud.server}/{cloud.server_id}"
    client, _ = _asked(cloud, **{f"GET {server}": cloud.not_running})
    assert client.running_ipv4(cloud.server_id) is None


@pytest.mark.parametrize(("cloud", "delete", "path"), DELETES)
def test_a_delete_of_what_is_gone_is_done_and_no_other_failure_is(
    cloud: Cloud, delete: str, path: str
) -> None:
    ours = path.rsplit("/", 1)[1]
    target = int(ours) if ours.isdigit() else ours
    gone = ProvisionError("gone", status=404)
    client, api = _asked(cloud, **{f"DELETE {path}": gone})
    getattr(client, delete)(target)
    assert api.called("DELETE", path)

    locked = ProvisionError("locked", status=423)
    client, _ = _asked(cloud, **{f"DELETE {path}": locked})
    with pytest.raises(ProvisionError, match="locked"):
        getattr(client, delete)(target)


def test_registry_is_the_overseer_table_and_every_provisioner_has_a_client() -> None:
    table = json.loads(FACTS.read_text())
    provisioners = {p["key"] for p in table if "Provision" in p["can"]}
    assert set(PROVIDERS) == provisioners == {"hetzner", "digitalocean"}


# Hetzner ------------------------------------------------------------------


def test_hetzners_catalog_is_what_can_be_created_where() -> None:
    """Server types still sold, priced (gross) per location, grouped as
    Hetzner sells them; locations by city."""
    api = FakeAPI(
        {
            ("GET", "/server_types?per_page=50"): {
                "server_types": [
                    {
                        "name": "cax11",
                        "cores": 2,
                        "memory": 4.0,
                        "disk": 40,
                        "cpu_type": "shared",
                        "architecture": "arm",
                        "deprecation": None,
                        "prices": [
                            {"location": "fsn1", "price_monthly": {"gross": "4.5100"}}
                        ],
                    },
                    {
                        "name": "cx11",
                        "cores": 1,
                        "memory": 2.0,
                        "disk": 20,
                        "cpu_type": "shared",
                        "architecture": "x86",
                        "deprecation": {"announced": "2024-06-06T00:00:00+00:00"},
                        "prices": [
                            {"location": "fsn1", "price_monthly": {"gross": "4.1500"}}
                        ],
                    },
                ]
            },
            ("GET", "/locations?per_page=50"): {
                "locations": [{"name": "fsn1", "city": "Falkenstein", "country": "DE"}]
            },
        }
    )
    assert HetznerClient(api).catalog() == {
        "sizes": [
            {
                "slug": "cax11",
                "group": "Shared vCPU, Arm",
                "memory_mb": 4096,
                "vcpus": 2,
                "disk_gb": 40,
                "prices": {"fsn1": "4.51"},
            }
        ],
        "regions": [{"slug": "fsn1", "name": "Falkenstein, DE"}],
    }


def test_hetzners_account_lists_its_servers_priced_where_they_are() -> None:
    """Hetzner has no billing API: the servers, and no spend."""
    api = FakeAPI(
        {
            ("GET", "/servers?per_page=50"): {
                "servers": [
                    {
                        "name": "my-app",
                        "server_type": {
                            "name": "cx23",
                            "prices": [
                                {
                                    "location": "fsn1",
                                    "price_monthly": {"gross": "5.0000"},
                                },
                                {
                                    "location": "nbg1",
                                    "price_monthly": {"gross": "4.1531"},
                                },
                            ],
                        },
                        "datacenter": {"location": {"name": "nbg1"}},
                        "created": "2026-08-01T09:00:00+00:00",
                        "labels": {"managed-by": "aegis", "aegis-project": "my-app"},
                    }
                ]
            }
        }
    )
    assert HetznerClient(api).account() == {
        "servers": [
            {
                "name": "my-app",
                "size": "cx23",
                "region": "nbg1",
                "price": "4.15",
                "created": "2026-08-01T09:00:00+00:00",
                "project": "my-app",
            }
        ],
        "month_to_date": None,
        "missing": [],
    }


# DigitalOcean -------------------------------------------------------------


def _client(routes: Routes) -> DigitalOceanClient:
    return DigitalOceanClient(FakeAPI(routes))


def _catalog_routes() -> dict[tuple[str, str], Any]:
    return {
        ("GET", "/sizes?per_page=200"): {
            "sizes": [
                {
                    "slug": "s-1vcpu-2gb",
                    "description": "Basic",
                    "memory": 2048,
                    "vcpus": 1,
                    "disk": 50,
                    "price_monthly": 12.0,
                    "regions": ["fra1", "nyc3", "sgp1"],
                    "available": True,
                },
                {
                    "slug": "s-1vcpu-512mb",
                    "description": "Basic",
                    "memory": 512,
                    "vcpus": 1,
                    "disk": 10,
                    "price_monthly": 4.0,
                    "regions": ["fra1"],
                    "available": False,
                },
            ]
        },
        ("GET", "/regions?per_page=200"): {
            "regions": [
                {"slug": "fra1", "name": "Frankfurt 1", "available": True},
                {"slug": "nyc3", "name": "New York 3", "available": True},
                {"slug": "sgp1", "name": "Singapore 1", "available": False},
            ]
        },
    }


def test_digitaloceans_catalog_is_what_can_be_created_where() -> None:
    """Sizes it offers now, each priced in the regions that take new
    droplets; a size or region DigitalOcean has closed is left out."""
    assert _client(_catalog_routes()).catalog() == {
        "sizes": [
            {
                "slug": "s-1vcpu-2gb",
                "group": "Basic",
                "memory_mb": 2048,
                "vcpus": 1,
                "disk_gb": 50,
                "prices": {"fra1": "12.00", "nyc3": "12.00"},
            }
        ],
        "regions": [
            {"slug": "fra1", "name": "Frankfurt 1"},
            {"slug": "nyc3", "name": "New York 3"},
        ],
    }


DROPLETS = {
    "droplets": [
        {
            "name": "my-app",
            "size_slug": "s-1vcpu-2gb",
            "size": {"price_monthly": 12.0},
            "region": {"slug": "tor1"},
            "created_at": "2026-09-01T10:00:00Z",
            "tags": ["managed-by-aegis", "aegis-project:my-app"],
        },
        {
            "name": "old-box",
            "size_slug": "s-1vcpu-1gb",
            "size": {"price_monthly": 6.0},
            "region": {"slug": "nyc1"},
            "created_at": "2025-01-05T08:00:00Z",
            "tags": [],
        },
    ]
}


def test_digitaloceans_account_lists_its_droplets_and_this_months_spend() -> None:
    """Each droplet with what it costs a month, aegis's own marked; and
    what the account has spent this month, from billing."""
    found = _client(
        {
            ("GET", "/droplets?per_page=200"): DROPLETS,
            ("GET", "/customers/my/balance"): {"month_to_date_usage": "23.17"},
        }
    ).account()
    assert found == {
        "servers": [
            {
                "name": "my-app",
                "size": "s-1vcpu-2gb",
                "region": "tor1",
                "price": "12.00",
                "created": "2026-09-01T10:00:00Z",
                "project": "my-app",
            },
            {
                "name": "old-box",
                "size": "s-1vcpu-1gb",
                "region": "nyc1",
                "price": "6.00",
                "created": "2025-01-05T08:00:00Z",
                "project": None,
            },
        ],
        "month_to_date": "23.17",
        "missing": [],
    }


def test_without_billing_read_the_spend_is_unknown_and_says_why() -> None:
    found = _client(
        {
            ("GET", "/droplets?per_page=200"): DROPLETS,
            ("GET", "/customers/my/balance"): ProvisionError("forbidden", status=403),
        }
    ).account()
    assert (found["month_to_date"], found["missing"]) == (None, ["billing:read"])


def test_without_droplet_read_it_says_which_scope() -> None:
    client = _client(
        {("GET", "/droplets?per_page=200"): ProvisionError("forbidden", status=403)}
    )
    with pytest.raises(ProvisionError, match="droplet:read"):
        client.account()


def test_firewall_opens_ssh_http_https_only_and_attaches_to_the_droplet() -> None:
    api = FakeAPI(digitalocean_routes())
    assert DigitalOceanClient(api).create_firewall("my-app", 77) == "fw-1"
    body = api.calls[-1][2]
    assert body is not None
    assert body["droplet_ids"] == [77]
    inbound = {(r["protocol"], r["ports"]) for r in body["inbound_rules"]}
    assert inbound == {("tcp", "22"), ("tcp", "80"), ("tcp", "443")}
    assert {r["protocol"] for r in body["outbound_rules"]} == {"tcp", "udp", "icmp"}


# DNS ----------------------------------------------------------------------


def test_cloudflare_finds_zone_by_suffix_and_creates_unproxied_record() -> None:
    api = FakeAPI(cloudflare_routes())
    assert CloudflareDNS(api).create_a_record("app.example.com", IP) == (
        "zone1",
        "rec1",
    )
    body = api.calls[-1][2]
    assert body == {
        "type": "A",
        "name": "app.example.com",
        "content": IP,
        "ttl": 60,
        "proxied": False,
    }


def test_porkbun_finds_the_domain_by_suffix_and_names_the_host_in_it() -> None:
    api = FakeAPI(porkbun_routes())
    assert PorkbunDNS(api).create_a_record("app.example.com", IP) == (
        "example.com",
        "123",
    )
    assert api.calls[-1][2] == {"name": "app", "type": "A", "content": IP, "ttl": "600"}


def test_porkbun_without_the_domain_says_where_to_turn_api_access_on() -> None:
    routes = porkbun_routes()
    routes[("POST", "/dns/retrieve/example.com")] = routes[
        ("POST", "/dns/retrieve/app.example.com")
    ]
    with pytest.raises(ProvisionError, match="app.example.com.*API ACCESS"):
        PorkbunDNS(FakeAPI(routes)).create_a_record("app.example.com", IP)


def test_cloudflare_without_zone_raises() -> None:
    routes = cloudflare_routes()
    routes[("GET", "/zones?name=example.com")] = {"result": []}
    routes[("GET", "/zones?name=com")] = {"result": []}
    with pytest.raises(ProvisionError, match="app.example.com"):
        CloudflareDNS(FakeAPI(routes)).create_a_record("app.example.com", IP)


# The requests themselves, and what is around them -------------------------


def test_mask_token_shows_last_four_only() -> None:
    assert mask_token(HCLOUD) == "...1234"
    assert HCLOUD[:-4] not in mask_token(HCLOUD)


def test_a_keys_fingerprint_is_the_one_ssh_keygen_prints() -> None:
    """``ssh-keygen -l -E md5``: it is what a cloud has the key under."""
    assert fingerprint() == "65:96:2d:fc:e8:d5:a9:11:64:0c:0f:ea:00:6e:5b:bd"


def test_cloud_init_user_data_runs_setup_script_with_home() -> None:
    data = cloud_init_user_data("#!/bin/bash\necho setup\n")
    assert data.startswith("#!/bin/bash\n")
    assert "export HOME=/root" in data
    assert "echo setup" in data


def test_json_requester_sends_bearer_and_parses_json() -> None:
    pool = FakePool(FakeResponse(200, b'{"ok": true}'))
    request = json_requester("https://api.test/v1", HCLOUD, pool=pool)
    assert request("POST", "/servers", {"a": 1}) == {"ok": True}
    assert pool.seen["url"] == "https://api.test/v1/servers"
    assert pool.seen["headers"]["Authorization"] == f"Bearer {HCLOUD}"
    assert pool.seen["json"] == {"a": 1}


def test_json_requester_carries_keys_in_the_body_for_an_api_that_wants_them() -> None:
    """Porkbun's: no Authorization header, the pair in every body."""
    pool = FakePool(FakeResponse(200, b'{"status": "SUCCESS"}'))
    keys = {"apikey": PK, "secretapikey": SK}
    request = json_requester("https://pb.test", body=keys, pool=pool)
    request("POST", "/dns/create/example.com", {"name": "app"})
    assert pool.seen["json"] == {"name": "app"} | keys
    assert "Authorization" not in pool.seen["headers"]


@pytest.mark.parametrize(
    ("status", "body", "said"),
    [
        (
            401,
            b'{"error": {"code": "unauthorized", "message": "no such token"}}',
            "no such token",
        ),
        (400, b'{"success": false, "errors": [{"message": "exists"}]}', "exists"),
        (401, b'{"id": "unauthorized", "message": "not known"}', "not known"),
    ],
    ids=["hetzner", "cloudflare", "digitalocean"],
)
def test_an_error_is_in_the_providers_words_without_the_token(
    status: int, body: bytes, said: str
) -> None:
    pool = FakePool(FakeResponse(status, body))
    request = json_requester("https://api.test/v1", HCLOUD, pool=pool)
    with pytest.raises(ProvisionError, match=said) as raised:
        request("GET", "/servers")
    assert raised.value.status == status
    assert HCLOUD not in str(raised.value)


def test_an_answer_with_nothing_in_it_is_read() -> None:
    request = json_requester("https://x", CF, pool=FakePool(FakeResponse(204, b"")))
    assert request("DELETE", "/ssh_keys/1") == {}


def test_sslip_name_dashes_the_ip() -> None:
    assert wait.sslip_name(IP) == "203-0-113-7.sslip.io"


def test_wait_until_gives_up_after_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wait.time, "sleep", lambda _s: None)
    calls: list[int] = []
    assert not wait.wait_until(lambda: calls.append(1) is not None, 3, 1)
    assert len(calls) == 3


def test_wait_for_dns_matches_ip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wait.time, "sleep", lambda _s: None)
    answers = iter(["198.51.100.1", IP])
    monkeypatch.setattr(wait.socket, "gethostbyname", lambda _h: next(answers))
    assert wait.wait_for_dns("app.example.com", IP, attempts=5)
