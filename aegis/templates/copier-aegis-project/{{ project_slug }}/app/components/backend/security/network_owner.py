"""Who owns the network a client address comes from, and whether that is a
hosting provider (a rented server) rather than a home, office or mobile
connection.

Reads MaxMind's free GeoLite2-ASN file, which ``refresh`` downloads into the
storage directory with ``MAXMIND_ACCOUNT_ID`` and ``MAXMIND_LICENSE_KEY``. Off
while either is blank or the file is not there yet: ``lookup`` answers None
and nothing is classified. A lookup reads the local file; no address leaves
the server.

``NetworkOwner.label`` names it on the Traffic page and in the traffic API.
What to do with a request from a hosting network (skip a cache seed, tighten
a limit, show a check) is each project's call.
"""

from dataclasses import dataclass
import io
from pathlib import Path
import tarfile
import time

import httpx
import maxminddb

from app.core.config import settings
from app.core.storage import CACHE_DIR, write_whole

EDITION = "GeoLite2-ASN"
# A file younger than this is not downloaded again as the scheduler starts,
# so a run of deploys does not spend MaxMind's daily download allowance.
FRESH_SECONDS = 24 * 3600
DOWNLOAD_URL = f"https://download.maxmind.com/geoip/databases/{EDITION}/download"

# Networks that rent out servers, by number: a name does not tell them apart
# (Google Cloud, 396982, and Google's own services, 15169, are both "Google
# LLC").
# ponytail: the big clouds only; add a number when the Traffic page shows a
# new crawler's network.
HOSTING_ASNS = frozenset(
    {
        396982,  # Google Cloud
        16509,  # Amazon AWS
        14618,  # Amazon AWS
        8075,  # Microsoft Azure
        45090,  # Tencent Cloud
        132203,  # Tencent Cloud
        37963,  # Alibaba Cloud
        45102,  # Alibaba Cloud
        31898,  # Oracle Cloud
        14061,  # DigitalOcean
        16276,  # OVH
        24940,  # Hetzner
        63949,  # Akamai Linode
        20473,  # Vultr
    }
)


@dataclass(frozen=True)
class NetworkOwner:
    """The network an address belongs to."""

    asn: int
    name: str
    hosting: bool

    @property
    def label(self) -> str:
        """How a page names it: ``Google LLC (hosting)``."""
        return f"{self.name} (hosting)" if self.hosting else self.name


def path() -> Path:
    """Where the downloaded file lives: on the shared volume, out of backups."""
    return Path(settings.STORAGE_ROOT) / CACHE_DIR / "network-owner" / f"{EDITION}.mmdb"


def enabled() -> bool:
    """Whether the lookup is configured (both MaxMind settings set)."""
    return bool(settings.MAXMIND_ACCOUNT_ID and settings.MAXMIND_LICENSE_KEY)


_opened: tuple[float, maxminddb.Reader] | None = None


def _reader() -> maxminddb.Reader | None:
    """The file, opened once and again after ``refresh`` replaces it; None
    while off or not downloaded yet."""
    global _opened
    if not enabled():
        return None
    try:
        mtime = path().stat().st_mtime
    except FileNotFoundError:
        return None
    if _opened is None or _opened[0] != mtime:
        if _opened is not None:
            _opened[1].close()
        _opened = (mtime, maxminddb.open_database(str(path())))
    return _opened[1]


def lookup(ip: str | None) -> NetworkOwner | None:
    """The network ``ip`` belongs to; None while off, or for an address the
    file does not know (a private one, a malformed one)."""
    reader = _reader() if ip else None
    if reader is None:
        return None
    try:
        found = reader.get(ip)
    except ValueError:
        return None
    if not isinstance(found, dict) or "autonomous_system_number" not in found:
        return None
    asn = int(found["autonomous_system_number"])
    name = str(found.get("autonomous_system_organization", ""))
    return NetworkOwner(asn, name, asn in HOSTING_ASNS)


async def refresh(transport: httpx.AsyncBaseTransport | None = None) -> bool:
    """Download the newest file over the old one; False while off. MaxMind
    updates it twice a week. The account ID and key go as a login, never in
    the URL, so they stay out of request traces."""
    if not enabled():
        return False
    async with httpx.AsyncClient(
        auth=(settings.MAXMIND_ACCOUNT_ID, settings.MAXMIND_LICENSE_KEY),
        follow_redirects=True,
        timeout=120,
        transport=transport,
    ) as client:
        reply = await client.get(DOWNLOAD_URL, params={"suffix": "tar.gz"})
    reply.raise_for_status()
    with tarfile.open(fileobj=io.BytesIO(reply.content), mode="r:gz") as archive:
        member = next(
            (m for m in archive if m.isfile() and m.name.endswith(".mmdb")), None
        )
        if member is None:
            raise ValueError(f"No .mmdb file in the {EDITION} download")
        content = archive.extractfile(member).read()  # type: ignore[union-attr]
    write_whole(path(), content)
    return True


async def refresh_job() -> bool:
    """The scheduled refresh, weekly and as the scheduler starts: skips a
    file younger than ``FRESH_SECONDS``."""
    target = path()
    if target.is_file() and time.time() - target.stat().st_mtime < FRESH_SECONDS:
        return False
    return await refresh()
