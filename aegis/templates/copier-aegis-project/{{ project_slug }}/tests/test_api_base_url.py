"""Every CLI that calls this app's own API needs its address.

``make serve`` shifts the published host port when 8000 is taken, while
the container keeps listening on ``PORT``. A CLI command runs on the
host, so it needs the published one. Before this, ``API_BASE_URL`` did
not exist at all and every caller fell back to a hardcoded
``localhost:8000``: the port moved and the clients did not follow.
"""

from typing import Any

import pytest

from app.core.config import Settings


@pytest.mark.parametrize(
    ("given", "url"),
    [
        ({"WEBSERVER_HOST_PORT": None}, "http://127.0.0.1:9123"),
        # ``make serve`` publishes 8001 while the container serves its own.
        ({"WEBSERVER_HOST_PORT": 8001}, "http://127.0.0.1:8001"),
        # A container or a tunnel names its own address.
        (
            {"WEBSERVER_HOST_PORT": 8001, "API_BASE_URL": "https://api.test"},
            "https://api.test",
        ),
    ],
    ids=["its_port", "the_published_port", "named"],
)
def test_it_is_the_published_port_unless_named(given: dict[str, Any], url: str) -> None:
    assert Settings(PORT=9123, **given).API_BASE_URL == url


def test_the_links_it_gives_out_follow_the_published_port_too() -> None:
    """Another app may hold 8000: an email's link, or the MCP URL an agent
    signs in at, must not land there."""
    moved = Settings(PORT=8000, WEBSERVER_HOST_PORT=8001, PUBLIC_BASE_URL="")
    named = Settings(WEBSERVER_HOST_PORT=8001, PUBLIC_BASE_URL="https://app.test")

    assert moved.PUBLIC_BASE_URL == "http://localhost:8001"
    assert named.PUBLIC_BASE_URL == "https://app.test"


def test_inside_a_container_it_is_the_webserver_on_its_own_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The published port is the host's business, not the container's.

    ``make serve`` publishes 8005 and writes it to .env.ports, which the
    container reads too - so the app computed its own address as the
    port it is not listening on and could not call its own API. And
    ``localhost`` is each container itself: a worker asking the app how it
    is heard "the webserver did not answer". By its service name, every
    container of the stack reaches it, the webserver too.
    """
    monkeypatch.setenv("DOCKER_CONTAINER", "1")
    settings = Settings(PORT=8000, WEBSERVER_HOST_PORT=8005)
    assert settings.API_BASE_URL == "http://webserver:8000"
