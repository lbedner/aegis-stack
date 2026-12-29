"""The admin paths are closed to the public internet unless opened on purpose.

Traefik's ``webserver-admin`` router sits behind an IP allowlist. Its default
was ``0.0.0.0/0``, which admits every address, so every deployed app shipped
those paths open. The default is now loopback and the private ranges: local
development still reaches them (Docker hands Traefik the browser's requests
from a 172.x gateway), and a public deployment opens them only by setting
``ADMIN_IP_ALLOWLIST``.
"""

import re
from typing import Any

import pytest

from tests.core._compose import load, render

PRIVATE = "127.0.0.1/32,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
# ``/health/detailed`` describes every component, its versions and tables: an
# operator's view. The bare ``/health/`` stays public, for load balancers.
ADMIN = {"/dashboard", "/docs", "/redoc", "/openapi.json", "/health/detailed"}


@pytest.mark.parametrize(
    ("overlay", "answers"),
    [
        ("", {}),
        (".dev", {"ingress_tls": True}),
        (".prod", {"ingress_tls": True}),
        (".prod", {"ingress_tls": True, "ingress_domain": "a.test"}),
    ],
)
def test_the_admin_paths_answer_private_addresses_only(
    overlay: str, answers: dict[str, Any]
) -> None:
    text = render(f"docker-compose{overlay}.yml.jinja", include_ingress=True, **answers)
    webserver = load(text)["services"]["webserver"]
    labels = dict(label.split("=", 1) for label in webserver["labels"])

    router = "traefik.http.routers.webserver-admin"
    assert set(re.findall(r"PathPrefix\(`(.+?)`\)", labels[f"{router}.rule"])) >= ADMIN
    assert "admin-ipallowlist" in labels[f"{router}.middlewares"].split(",")
    allowed = "traefik.http.middlewares.admin-ipallowlist.ipallowlist.sourcerange"
    assert labels[allowed] == f"${{ADMIN_IP_ALLOWLIST:-{PRIVATE}}}"
