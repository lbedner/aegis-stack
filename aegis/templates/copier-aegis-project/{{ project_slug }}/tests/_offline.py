"""Nothing the app does in a test reaches for the internet: the check that a
stack runs with no network. It holds this process's Python sockets while a
test runs, not a program one starts nor what an import does. A lookup or a
connection to an outside host is refused, as with the network off, and
noted; the test that made it fails when it ends (``conftest._offline``),
even where the code took the refusal quietly. This machine, private addresses and the names
that never resolve outside (``localhost``, a compose service, ``.test``)
are not outside."""

from collections.abc import Generator
from contextlib import contextmanager
import socket
from typing import Any
from unittest.mock import patch

from app.core.safe_fetch import is_public

# Reserved: none of them is ever a host on the internet (RFC 2606, 6761,
# 6762), and Docker's own name for the machine it runs on.
INSIDE = ("test", "example", "invalid", "localhost", "local", "internal")


def _name(host: object) -> str:
    return host.decode() if isinstance(host, bytes) else str(host or "")


def outside(host: object) -> bool:
    """Whether ``host`` (a name or an address) is one on the internet."""
    name = _name(host)
    try:
        return is_public(name)
    except ValueError:
        labels = name.rstrip(".").lower().split(".")
        return len(labels) > 1 and labels[-1] not in INSIDE


@contextmanager
def refused() -> Generator[list[str]]:
    """The outside hosts asked for meanwhile, each refused."""
    asked: list[str] = []
    look_up, connect = socket.getaddrinfo, socket.socket.connect
    connect_ex = socket.socket.connect_ex

    def check(host: object) -> None:
        if outside(host):
            asked.append(_name(host))
            raise socket.gaierror(socket.EAI_NONAME, f"offline in tests: {_name(host)}")

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        check(host)
        return look_up(host, *args, **kwargs)

    def check_address(sock: socket.socket, address: Any) -> None:
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            check(address[0])

    def checked(sock: socket.socket, address: Any) -> None:
        check_address(sock, address)
        connect(sock, address)

    def checked_ex(sock: socket.socket, address: Any) -> int:
        check_address(sock, address)
        return connect_ex(sock, address)

    with (
        patch.object(socket, "getaddrinfo", getaddrinfo),
        patch.object(socket.socket, "connect", checked),
        patch.object(socket.socket, "connect_ex", checked_ex),
    ):
        yield asked
