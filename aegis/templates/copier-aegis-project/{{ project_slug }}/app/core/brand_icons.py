"""A brand's logo by its domain: the marks the app ships, and the one
fetcher of the rest (a payee's in finance, a provider's in the AI catalog).

``fetch_icons`` never fails a caller. A domain answered with no usable icon
comes back as None, an answer worth storing (so a miss is not retried every
time); one nothing answered for (no network) is left out, so nothing is
stored for it. It never runs inside a request; callers fetch in the
background or at sync time and store the bytes.
"""

import asyncio
import base64
from collections.abc import Iterable
import functools
from pathlib import Path

import httpx

UPSTREAM = "https://www.google.com/s2/favicons"
ICON_SIZE = 64
CONCURRENCY = 24
TIMEOUT_SECONDS = 4.0


def domain_of(url: str | None) -> str | None:
    """The bare host of a URL or a typed address: scheme, path, query and a
    leading ``www.`` dropped. None when it was never a domain."""
    raw = (url or "").strip()
    if not raw:
        return None
    host = raw.split("//", 1)[-1]  # drop any scheme
    host = host.split("/", 1)[0]  # drop any path
    host = host.split("?", 1)[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    # A bare host has a dot and no spaces; anything else was not a domain.
    return host if ("." in host and " " not in host and len(host) > 3) else None


@functools.cache
def shipped(path: Path) -> str:
    """The base64 of a mark the app ships, read once."""
    return base64.b64encode(path.read_bytes()).decode()


async def fetch_icons(
    domains: Iterable[str], *, transport: httpx.AsyncBaseTransport | None = None
) -> dict[str, str | None]:
    """``{domain: base64 png or None}`` for each domain answered for,
    fetched concurrently. ``transport`` is for tests (an ``httpx.MockTransport``)."""
    wanted = list(dict.fromkeys(domains))
    semaphore = asyncio.Semaphore(CONCURRENCY)
    results: dict[str, str | None] = {}

    async def one(client: httpx.AsyncClient, domain: str) -> None:
        async with semaphore:
            try:
                response = await client.get(
                    UPSTREAM, params={"sz": ICON_SIZE, "domain": domain}
                )
            except httpx.HTTPError:
                return  # no network, a timeout: no answer
        found = response.status_code == 200 and response.content
        results[domain] = base64.b64encode(response.content).decode() if found else None

    # follow_redirects: the service answers 301 to its real asset host, and
    # httpx does not follow by default; without it every icon would miss.
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, follow_redirects=True, transport=transport
    ) as client:
        await asyncio.gather(*(one(client, d) for d in wanted))
    return results
