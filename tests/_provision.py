"""The clouds and DNS providers ``aegis deploy-provision`` talks to, answering
without an account."""

from typing import Any

from aegis.core.provision.http import ProvisionError
from aegis.core.provision.provider import ssh_fingerprint

HCLOUD = "hcloud-secret-token-1234"
DO_TOKEN = "do-secret-token-5678"
CF = "cf-secret-token-9876"
PK, SK = "pk1_" + "a" * 24, "sk1_" + "b" * 24  # Porkbun's key pair
PUBKEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl me@laptop"
IP = "203.0.113.7"


class FakeAPI:
    """Route table standing in for an HTTP API: (method, path) -> response."""

    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def __call__(
        self, method: str, path: str, body: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls.append((method, path, body))
        response = self.routes[(method, path)]
        if isinstance(response, Exception):
            raise response
        return response

    def called(self, method: str, path: str) -> bool:
        return any(c[0] == method and c[1] == path for c in self.calls)


def hetzner_routes() -> dict[tuple[str, str], Any]:
    return {
        ("GET", "/server_types?per_page=50"): {
            "server_types": [
                {
                    "name": "cx23",
                    "cores": 2,
                    "memory": 4.0,
                    "disk": 40,
                    "cpu_type": "shared",
                    "architecture": "x86",
                    "deprecation": None,
                    "prices": [
                        {
                            "location": "nbg1",
                            "price_monthly": {"net": "3.4900", "gross": "4.1531"},
                        }
                    ],
                }
            ]
        },
        ("GET", "/locations?per_page=50"): {
            "locations": [{"name": "nbg1", "city": "Nuremberg", "country": "DE"}]
        },
        ("GET", f"/ssh_keys?fingerprint={fingerprint()}"): {"ssh_keys": []},
        ("POST", "/ssh_keys"): {"ssh_key": {"id": 11}},
        ("POST", "/servers"): {
            "server": {
                "id": 42,
                "status": "initializing",
                "public_net": {"ipv4": {"ip": IP}},
            }
        },
        ("GET", "/servers/42"): {
            "server": {
                "id": 42,
                "status": "running",
                "public_net": {"ipv4": {"ip": IP}},
            }
        },
        ("DELETE", "/servers/42"): {"action": {"id": 1}},
        ("DELETE", "/ssh_keys/11"): {},
    }


def digitalocean_routes() -> dict[tuple[str, str], Any]:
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
                    "regions": ["tor1", "fra1"],
                    "available": True,
                }
            ]
        },
        ("GET", "/regions?per_page=200"): {
            "regions": [
                {"slug": "tor1", "name": "Toronto 1", "available": True},
                {"slug": "fra1", "name": "Frankfurt 1", "available": True},
                {"slug": "sgp1", "name": "Singapore 1", "available": True},
            ]
        },
        ("GET", f"/account/keys/{fingerprint()}"): ProvisionError(
            "not found", status=404
        ),
        ("POST", "/account/keys"): {"ssh_key": {"id": 21}},
        # The IP arrives after create, once the droplet is up.
        ("POST", "/droplets"): {
            "droplet": {"id": 77, "status": "new", "networks": {"v4": []}}
        },
        ("GET", "/droplets/77"): {
            "droplet": {
                "id": 77,
                "status": "active",
                "networks": {
                    "v4": [
                        {"ip_address": "10.10.0.5", "type": "private"},
                        {"ip_address": IP, "type": "public"},
                    ]
                },
            }
        },
        ("POST", "/firewalls"): {"firewall": {"id": "fw-1"}},
        ("DELETE", "/firewalls/fw-1"): {},
        ("DELETE", "/droplets/77"): {},
        ("DELETE", "/account/keys/21"): {},
    }


def cloudflare_routes() -> dict[tuple[str, str], Any]:
    return {
        ("GET", "/zones?name=app.example.com"): {"result": []},
        ("GET", "/zones?name=example.com"): {"result": [{"id": "zone1"}]},
        ("POST", "/zones/zone1/dns_records"): {"result": {"id": "rec1"}},
        ("DELETE", "/zones/zone1/dns_records/rec1"): {"result": {"id": "rec1"}},
    }


def porkbun_routes() -> dict[tuple[str, str], Any]:
    absent = ProvisionError("POST /dns/retrieve: HTTP 400: Invalid domain.", 400)
    return {
        ("POST", "/dns/retrieve/app.example.com"): absent,
        ("POST", "/dns/retrieve/example.com"): {"status": "SUCCESS", "records": []},
        ("POST", "/dns/create/example.com"): {"status": "SUCCESS", "id": 123},
        ("POST", "/dns/delete/example.com/123"): {"status": "SUCCESS"},
    }


def fingerprint() -> str:
    return ssh_fingerprint(PUBKEY)


class FakeResponse:
    def __init__(self, status: int, data: bytes) -> None:
        self.status = status
        self.data = data


class FakePool:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.seen: dict[str, Any] = {}

    def request(self, method: str, url: str, **kwargs: Any) -> FakeResponse:
        self.seen = {"method": method, "url": url, **kwargs}
        return self.response
