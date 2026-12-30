"""``network-owner``: ``lookup`` prints the owner on stdout, and ``refresh``
fails naming what to set while the lookup is off."""

from unittest.mock import AsyncMock

import pytest

from app.components.backend.security import network_owner
from app.core.config import settings
from tests._cli import invoke


def test_lookup_prints_the_owner_and_whether_it_rents_servers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        network_owner,
        "lookup",
        lambda ip: network_owner.NetworkOwner(396982, "Google LLC", True),
    )
    result = invoke(["network-owner", "lookup", "34.31.203.120"])
    assert result.exit_code == 0
    assert result.output.strip() == "AS396982 Google LLC (hosting)"


def test_lookup_fails_for_an_address_it_cannot_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(network_owner, "lookup", lambda ip: None)
    result = invoke(["network-owner", "lookup", "10.0.0.1"])
    assert result.exit_code == 1
    assert result.output == ""


def test_refresh_fails_while_off_naming_what_to_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "MAXMIND_ACCOUNT_ID", "")
    result = invoke(["network-owner", "refresh"])
    assert result.exit_code == 1
    assert "MAXMIND_ACCOUNT_ID" in result.stderr


def test_refresh_says_where_the_file_went(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(network_owner, "refresh", AsyncMock(return_value=True))
    result = invoke(["network-owner", "refresh"])
    assert result.exit_code == 0
    assert str(network_owner.path()) in result.stderr
