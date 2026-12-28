"""With no Postgres a test skips, unless the run said there is one: then a
skip would hide that it never came up."""

import socket
from pathlib import Path

import pytest

from . import conftest


@pytest.fixture(autouse=True)
def _nothing_listening(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as taken:
        taken.bind(("localhost", 0))
        monkeypatch.setattr(conftest, "POSTGRES_PORT", taken.getsockname()[1])


def test_a_developer_without_one_skips(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("POSTGRES_TEST_PASSWORD", raising=False)

    with pytest.raises(pytest.skip.Exception):
        conftest.need_postgres()


def test_one_that_refuses_the_password_is_not_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another project's, on the same port."""
    psql = tmp_path / "psql"
    psql.write_text("#!/bin/sh\necho 'password authentication failed' >&2\nexit 2\n")
    psql.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.delenv("POSTGRES_TEST_PASSWORD", raising=False)
    with socket.create_server(("localhost", 0)) as listening:
        monkeypatch.setattr(conftest, "POSTGRES_PORT", listening.getsockname()[1])

        with pytest.raises(pytest.skip.Exception, match="authentication failed"):
            conftest.need_postgres()


def test_a_run_promised_one_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("POSTGRES_TEST_PASSWORD", "postgres")

    with pytest.raises(pytest.fail.Exception):
        conftest.need_postgres()
