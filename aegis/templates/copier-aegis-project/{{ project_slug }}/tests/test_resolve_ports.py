"""Tests for scripts/resolve_ports.py, the Python port of resolve-ports.sh.

``make serve`` / ``uv run poe serve`` both call ``resolve_ports`` to pick free
host ports so a busy default (another stack, a local Postgres on 5432, etc.)
doesn't kill the run with "bind: address already in use". These tests pin
the port-scan logic and the ``.env.ports`` write contract that
``app/core/config.py``'s ``Settings`` depends on (see
``tests/test_host_port_resolution.py``): a port it has no field for is never
persisted, because ``Settings`` rejects unknown keys.
"""

from __future__ import annotations

from collections.abc import Iterator
import errno
from pathlib import Path
import socket

import pytest

from scripts import resolve_ports as resolve_ports_module
from scripts.resolve_ports import (
    _find_free_port,
    _is_free,
    docs_port,
    resolve_ports,
)


def _listen_free() -> socket.socket:
    """Bind and listen on an OS-assigned free port (avoids fixed-port flakiness)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    return sock


@pytest.fixture
def busy() -> Iterator[int]:
    """A port something is listening on."""
    with _listen_free() as sock:
        yield sock.getsockname()[1]


def _free_port() -> int:
    """Return a currently-free port (bound to 0, then closed)."""
    sock = _listen_free()
    port = sock.getsockname()[1]
    sock.close()
    return port


EINVAL = OSError(errno.EINVAL, "self-connect")


class _FakeSocket:
    def __init__(self, outcomes: list[Exception | None]) -> None:
        self._outcomes = outcomes
        self.calls = 0

    def settimeout(self, timeout: float) -> None:
        pass

    def connect(self, address: tuple[str, int]) -> None:
        outcome = self._outcomes[self.calls]
        self.calls += 1
        if outcome is not None:
            raise outcome

    def close(self) -> None:
        pass


class TestFindFreePort:
    def test_returns_base_port_when_free(self) -> None:
        base = _free_port()
        assert _find_free_port(base, max_attempts=5) == base

    def test_skips_a_busy_port(self, busy: int) -> None:
        assert _find_free_port(busy, max_attempts=50) > busy

    def test_raises_when_range_exhausted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(resolve_ports_module, "_is_free", lambda port: False)
        with pytest.raises(RuntimeError):
            _find_free_port(50000, max_attempts=3)


class TestBothLoopbacks:
    """Compose publishes on 127.0.0.1, but a shell reaches the stack at
    ``localhost``, which is ``::1`` first where there is one: a port
    another process holds there is not free, or that process answers."""

    def test_a_port_taken_on_ipv6_alone_is_not_free(self) -> None:
        try:
            other = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
            other.bind(("::1", 0))
        except OSError:
            pytest.skip("no IPv6 loopback on this machine")
        other.listen(1)
        try:
            assert _is_free(other.getsockname()[1]) is False
        finally:
            other.close()

    @pytest.mark.parametrize(
        "refusal",
        [
            OSError(errno.EADDRNOTAVAIL, "no ::1"),
            OSError(errno.EHOSTUNREACH, "no route"),
            OSError(errno.EAFNOSUPPORT, "no IPv6"),
            TimeoutError(),
        ],
    )
    def test_a_machine_with_no_ipv6_loopback_still_finds_ports(
        self, monkeypatch: pytest.MonkeyPatch, refusal: OSError
    ) -> None:
        """Whatever it says in place of an answer: reading it as taken
        would leave ``make serve`` no port at all."""

        def unreachable(*_: object, **__: object) -> socket.socket:
            raise refusal

        port = _free_port()
        monkeypatch.setattr(socket, "create_connection", unreachable)
        assert _is_free(port) is True


def test_no_answer_in_time_is_settled_by_taking_the_port(
    busy: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows is slower to refuse a connection than the probe waits: read as
    busy, that left ``make serve`` no port at all."""

    def silent(*_: object) -> None:
        raise TimeoutError

    free = _free_port()
    monkeypatch.setattr(socket.socket, "connect", silent)
    assert _is_free(free) is True
    assert _is_free(busy) is False


@pytest.mark.parametrize(
    ("outcomes", "free"),
    [
        # A successful connect means something IS listening.
        pytest.param([EINVAL, None], False, id="then_answered"),
        pytest.param([EINVAL] * 3, False, id="persistent_falls_back_to_busy"),
        pytest.param([ConnectionRefusedError()], True, id="refused"),
    ],
)
def test_an_einval_is_asked_again_never_taken_for_busy(
    monkeypatch: pytest.MonkeyPatch, outcomes: list[Exception | None], free: bool
) -> None:
    """A connect() to a just-freed ephemeral port can self-collide with
    EINVAL on macOS; this is not a real "in use" signal and must be retried,
    not mistaken for busy."""
    fake = _FakeSocket(outcomes)
    # The retry is the IPv4 probe's: count its attempts alone.
    monkeypatch.setattr(resolve_ports_module, "_answers_on_ipv6", lambda port: False)
    monkeypatch.setattr(resolve_ports_module.socket, "socket", lambda *a, **k: fake)
    assert _is_free(12345) is free
    assert fake.calls == len(outcomes)


def _resolved(ports_file: Path, *wanted: str) -> dict[str, int]:
    """The ports chosen for the webserver and ``wanted``, written to
    ``ports_file``."""
    every = ("ingress", "postgres", "redis", "ollama", "browser", "storage")
    asked = dict.fromkeys(every, False) | dict.fromkeys(wanted, True)
    return resolve_ports(ports_file=ports_file, **asked)


class TestResolvePorts:
    @pytest.fixture(autouse=True)
    def _identity_port_scan(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Return each base port unshifted, so these tests exercise the
        key-allowlist and env-override wiring deterministically without
        depending on which ports happen to be free (the scan itself is
        covered by TestFindFreePort)."""
        monkeypatch.setattr(
            resolve_ports_module,
            "_find_free_port",
            lambda start, max_attempts=20: start,
        )

    @pytest.mark.parametrize(
        ("wanted", "base", "key", "kept"),
        [
            # Host-side CLI commands call this app's own API, so the port
            # compose published has to reach Settings like any other.
            ((), "WEBSERVER_PORT_BASE", "WEBSERVER_HOST_PORT", True),
            (("postgres",), "POSTGRES_PORT_BASE", "POSTGRES_HOST_PORT", True),
            (("redis",), "REDIS_PORT_BASE", "REDIS_HOST_PORT", True),
            (("ollama",), "OLLAMA_PORT_BASE", "OLLAMA_HOST_PORT", True),
            (("browser",), "BROWSER_PORT_BASE", "BROWSER_HOST_PORT", True),
            (("ingress",), "INGRESS_DASHBOARD_BASE", "INGRESS_DASHBOARD_PORT", True),
            # A shell on the host reaches both at the port compose published.
            (("hearing",), "HEARING_PORT_BASE", "HEARING_HOST_PORT", True),
            (("embeddings",), "EMBEDDINGS_PORT_BASE", "EMBEDDINGS_HOST_PORT", True),
            # ``Settings`` has no field for these and loads the file with
            # ``extra="forbid"``; only compose's environment needs them.
            (("ingress",), "INGRESS_PORT_BASE", "INGRESS_HTTP_PORT", False),
            (("storage",), "SEAWEEDFS_PORT_BASE", "SEAWEEDFS_HOST_PORT", False),
        ],
    )
    def test_each_service_gets_a_port_kept_where_settings_reads_it(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        wanted: tuple[str, ...],
        base: str,
        key: str,
        kept: bool,
    ) -> None:
        monkeypatch.setenv(base, "41401")
        ports_file = tmp_path / ".env.ports"

        assert _resolved(ports_file, *wanted)[key] == 41401

        assert (f"{key}=41401" in ports_file.read_text()) is kept
        assert (key in ports_file.read_text()) is kept

    def test_each_run_writes_only_what_it_was_asked_for(self, tmp_path: Path) -> None:
        ports_file = tmp_path / ".env.ports"
        ports_file.write_text("STALE_KEY=1\n")

        assert set(_resolved(ports_file)) == {"WEBSERVER_HOST_PORT"}

        assert "STALE_KEY" not in ports_file.read_text()

    @pytest.mark.parametrize(
        ("free", "base", "expected"),
        [
            (True, None, 41500),  # last run's port, still free: kept
            (False, None, 8000),  # taken since: the scan from the base
            (True, "41430", 41430),  # a base asked for: it wins
        ],
    )
    def test_a_stack_keeps_last_runs_port_while_it_is_free(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        free: bool,
        base: str | None,
        expected: int,
    ) -> None:
        """A restart lands where the last run did, so what was saved with
        the URL (a bookmark, an MCP client) keeps reaching this stack."""
        monkeypatch.delenv("WEBSERVER_PORT_BASE", raising=False)
        if base:
            monkeypatch.setenv("WEBSERVER_PORT_BASE", base)
        monkeypatch.setattr(resolve_ports_module, "_is_free", lambda port: free)
        ports_file = tmp_path / ".env.ports"
        ports_file.write_text("# last run\nWEBSERVER_HOST_PORT=41500\n")

        assert _resolved(ports_file)["WEBSERVER_HOST_PORT"] == expected
        assert f"WEBSERVER_HOST_PORT={expected}" in ports_file.read_text()


class TestDocsPort:
    """``make docs-serve`` picks a port the way ``make serve`` does.

    A hardcoded 8001 is the port a second stack's webserver lands on and
    the port this project's own compose publishes, so the docs server
    failed to bind whenever anything else was already up. Nothing about
    a docs preview needs a fixed port.
    """

    def test_it_takes_the_base_port_when_free(self) -> None:
        base = _free_port()
        assert docs_port(base) == base

    def test_it_steps_past_a_busy_port_and_says_where_it_landed(
        self, busy: int, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A resolved port is useless if the user cannot see it."""
        chosen = docs_port(busy)
        assert chosen > busy
        assert str(chosen) in capsys.readouterr().err
