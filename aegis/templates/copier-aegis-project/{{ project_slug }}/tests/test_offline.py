"""The guard that keeps the suite, and so the app, off the internet
(``_offline``), and what of the app only a file can say about it."""

import os
from pathlib import Path
import socket
import subprocess
import sys

import httpx
import pytest

from app.core.config import settings
from tests._offline import outside, refused
from tests.conftest import PROVIDER_KEY_ENV_VARS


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


def test_provider_keys_in_the_environment_do_not_reach_settings(
    tmp_path: Path,
) -> None:
    """Provider keys in ``.env`` or the shell are cleared before ``settings``
    loads, so a developer's own keys never leak into the test suite."""
    root = Path(__file__).parents[1]
    # A stack without AI declares neither, and settings reject unknown keys.
    declared = [
        name
        for name in ("GOOGLE_API_KEY", "OPENAI_API_KEY")
        if name in type(settings).model_fields
    ]
    (tmp_path / ".env").write_text(
        "".join(f"{name}=from-dotenv\n" for name in declared), encoding="utf-8"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(root)
    env["GOOGLE_API_KEY"] = "from-env"
    env["ANTHROPIC_API_KEY"] = "from-env"
    env.pop("OPENAI_API_KEY", None)

    probe = (
        "import asyncio, os\n"
        "import tests.conftest\n"
        "from app.core import secrets\n"
        "from app.core.config import settings\n"
        "for name in ('GOOGLE_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY'):\n"
        "    assert os.environ.get(name) == '', (name, os.environ.get(name))\n"
        "    assert not getattr(settings, name, None), (name, getattr(settings, name, None))\n"
        "    assert asyncio.run(secrets.get(name)) is None, name\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr or result.stdout


def test_every_registered_ai_provider_key_is_cleared_for_tests() -> None:
    """Every AI provider's declared API key is in ``PROVIDER_KEY_ENV_VARS``."""
    try:
        from app.services.ai.models.providers import PROVIDERS
    except ModuleNotFoundError:
        pytest.skip("AI service not included in this stack")

    declared = {spec.env_var for spec in PROVIDERS.values()}
    assert declared <= set(PROVIDER_KEY_ENV_VARS)
