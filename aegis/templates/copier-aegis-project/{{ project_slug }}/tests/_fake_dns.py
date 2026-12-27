"""Fake DNS and a recording web for ``app.core.safe_fetch``, so guarded
fetches are tested without the network: "refused" then means refused
before any connection, not refused by a closed port."""

from collections.abc import Callable
from functools import partial

import httpx
import pytest

from app.core import safe_fetch


def resolving_to(monkeypatch: pytest.MonkeyPatch, *answers: list[str]) -> list[str]:
    """Each lookup takes the next answer (the last repeats). Returns the
    hosts asked."""
    asked: list[str] = []
    pending = list(answers)

    async def resolve(host: str, port: int) -> list[str]:
        asked.append(host)
        return pending.pop(0) if len(pending) > 1 else pending[0]

    monkeypatch.setattr(safe_fetch, "_resolve", resolve)
    return asked


def web_answers(
    monkeypatch: pytest.MonkeyPatch, answer: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    """``httpx.AsyncClient`` is answered by ``answer``; what it was asked."""
    asked: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return answer(request)

    client = partial(httpx.AsyncClient, transport=httpx.MockTransport(handle))
    monkeypatch.setattr(httpx, "AsyncClient", client)
    return asked


def answering(
    monkeypatch: pytest.MonkeyPatch, *responses: httpx.Response
) -> list[httpx.Request]:
    """Every ``httpx.AsyncClient`` answers with the next response (the last
    repeats). Returns the requests that reached it."""
    pending = list(responses)
    return web_answers(
        monkeypatch, lambda _: pending.pop(0) if len(pending) > 1 else pending[0]
    )


def resend_domains(monkeypatch: pytest.MonkeyPatch, *domains: tuple[str, str]) -> None:
    """Resend holds these domains, each ``(name, status)``."""
    from datetime import UTC, datetime

    from app.services.ops.adapters.resend import ResendAdapter
    from app.services.ops.types import DomainStatus

    async def list_domains(self: object) -> list[DomainStatus]:
        return [
            DomainStatus(name, status == "verified", status, datetime.now(UTC))
            for name, status in domains
        ]

    monkeypatch.setattr(ResendAdapter, "list_domains", list_domains)
