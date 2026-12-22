"""The guard that keeps the suite, and so the app, off the internet
(``_offline``), and what of the app only a file can say about it."""

from pathlib import Path
import socket

import httpx
import pytest

from tests._offline import outside, refused


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "::1", "10.0.0.5", "169.254.169.254", "localhost", "redis", None]
    + ["host.docker.internal", "shop.example", b"nowhere.invalid"],
)
def test_this_machine_and_reserved_names_are_not_outside(host: object) -> None:
    assert not outside(host)


@pytest.mark.parametrize("host", ["huggingface.co", b"google.com", "8.8.8.8"])
def test_the_internet_is_outside(host: object) -> None:
    assert outside(host)


async def test_an_outside_request_is_refused_and_noted() -> None:
    with refused() as asked:
        async with httpx.AsyncClient() as client:
            with pytest.raises(httpx.ConnectError):
                await client.get("https://huggingface.co/")
        with socket.socket() as raw, pytest.raises(OSError, match="offline"):
            raw.connect(("8.8.8.8", 53))
    assert asked == ["huggingface.co", "8.8.8.8"]


def test_an_image_built_here_starts_without_building_again() -> None:
    """``pull_policy: build`` builds at every ``up``, from the network."""
    compose = (Path(__file__).parents[1] / "docker-compose.yml").read_text()
    assert "pull_policy: build" not in compose


def test_the_image_reports_nothing_home() -> None:
    root = Path(__file__).parents[1]
    image, needs = ((root / f).read_text() for f in ("Dockerfile", "pyproject.toml"))
    for package, off in {
        "pydantic-ai": "PYDANTIC_AI_NO_VERSION_CHECK=1",
        "onnxruntime": "ORT_DISABLE_TELEMETRY=1",
    }.items():
        assert package not in needs or off in image
