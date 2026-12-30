"""Who owns a client's network: off until both MaxMind settings are set, a
hosting network told apart by number, and the file downloaded with the
account ID and key as a login, never in the URL."""

import io
import os
from pathlib import Path
import tarfile
import time
from typing import Any

import httpx
import pytest

from app.components.backend.security import network_owner
from app.core.config import settings


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "MAXMIND_ACCOUNT_ID", "123456")
    monkeypatch.setattr(settings, "MAXMIND_LICENSE_KEY", "key_abc")
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path))


class _File:
    """The answers a GeoLite2-ASN file gives, by address."""

    def __init__(self, rows: dict[str, dict[str, Any]]) -> None:
        self.rows = rows

    def get(self, ip: str) -> dict[str, Any] | None:
        if ip == "not-an-ip":
            raise ValueError("not an address")
        return self.rows.get(ip)


COMCAST = "Comcast Cable Communications, LLC"
ROWS = {
    "34.31.203.120": {
        "autonomous_system_number": 396982,
        "autonomous_system_organization": "Google LLC",
    },
    "8.8.8.8": {
        "autonomous_system_number": 15169,
        "autonomous_system_organization": "Google LLC",
    },
    "73.111.155.14": {
        "autonomous_system_number": 7922,
        "autonomous_system_organization": COMCAST,
    },
}


@pytest.fixture
def known(configured: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network_owner, "_reader", lambda: _File(ROWS))


@pytest.mark.parametrize(
    ("ip", "owner", "label"),
    [
        ("34.31.203.120", (396982, "Google LLC", True), "Google LLC (hosting)"),
        # Same name, Google's own network: not a rented server.
        ("8.8.8.8", (15169, "Google LLC", False), "Google LLC"),
        ("73.111.155.14", (7922, COMCAST, False), COMCAST),
    ],
    ids=["a rented server", "the same company's own", "a home"],
)
def test_a_cloud_server_is_hosting_by_number_not_name(
    known: None, ip: str, owner: tuple[int, str, bool], label: str
) -> None:
    found = network_owner.lookup(ip)
    assert found == network_owner.NetworkOwner(*owner)
    assert found is not None and found.label == label


@pytest.mark.parametrize("ip", ["", "10.0.0.1", "not-an-ip"])
def test_an_address_the_file_cannot_place_has_no_owner(known: None, ip: str) -> None:
    assert network_owner.lookup(ip) is None


async def test_off_without_both_settings(
    configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "MAXMIND_ACCOUNT_ID", "")

    def answer(request: httpx.Request) -> httpx.Response:
        raise AssertionError("nothing is downloaded while off")

    assert network_owner.lookup("34.31.203.120") is None
    assert await network_owner.refresh(transport=httpx.MockTransport(answer)) is False
    assert not network_owner.path().exists()


def test_on_but_not_downloaded_yet_has_no_owner(configured: None) -> None:
    assert network_owner.lookup("34.31.203.120") is None


def test_a_broken_file_has_no_owner_rather_than_an_error(configured: None) -> None:
    """A bad download must not take the Traffic page down with it."""
    network_owner.path().parent.mkdir(parents=True)
    network_owner.path().write_bytes(b"not a database")
    assert network_owner.lookup("34.31.203.120") is None


def _archive(content: bytes | None) -> bytes:
    """A download as MaxMind sends it; None leaves the file out."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        if content is not None:
            member = tarfile.TarInfo("GeoLite2-ASN_20261130/GeoLite2-ASN.mmdb")
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    return buffer.getvalue()


async def test_refresh_downloads_with_a_login_not_a_url_key(
    configured: None,
) -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, content=_archive(b"MMDB"))

    assert await network_owner.refresh(transport=httpx.MockTransport(answer)) is True

    assert network_owner.path().read_bytes() == b"MMDB"
    (request,) = asked
    assert "key_abc" not in str(request.url)
    assert request.headers["authorization"].startswith("Basic ")


async def test_an_archive_without_the_file_is_refused(configured: None) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_archive(None))

    with pytest.raises(ValueError):
        await network_owner.refresh(transport=httpx.MockTransport(answer))
    assert not network_owner.path().parent.exists()


@pytest.mark.parametrize(
    ("age", "fetched"),
    [(None, True), (-60, False), (60, True)],
    ids=["none yet", "fresh", "old"],
)
async def test_the_job_fetches_a_file_that_is_missing_or_old(
    configured: None,
    monkeypatch: pytest.MonkeyPatch,
    age: int | None,
    fetched: bool,
) -> None:
    """``age`` is in seconds past the ``FRESH_SECONDS`` a file is kept."""
    asked: list[bool] = []

    async def refresh() -> bool:
        asked.append(True)
        return True

    monkeypatch.setattr(network_owner, "refresh", refresh)
    if age is not None:
        file = network_owner.path()
        file.parent.mkdir(parents=True)
        file.write_bytes(b"MMDB")
        written = time.time() - network_owner.FRESH_SECONDS - age
        os.utime(file, (written, written))

    assert await network_owner.refresh_job() is fetched
    assert asked == [True] * fetched
