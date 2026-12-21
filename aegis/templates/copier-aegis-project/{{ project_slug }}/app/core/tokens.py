"""Secret tokens a machine shows the app instead of a session (an MCP
client, a runner): minted once, shown once, kept only as a digest,
with a short hint to tell them apart."""

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import secrets

from app.core.time import utcnow

# How often a token's use is noted: each note is a write, and a machine
# may ask every few seconds.
NOTED_EVERY = timedelta(minutes=1)


@dataclass(frozen=True)
class Minted:
    value: str
    digest: str
    hint: str


def mint(prefix: str) -> Minted:
    """A new token starting ``prefix``: its value (to show once), and the
    digest and hint to keep."""
    value = prefix + secrets.token_urlsafe(32)
    return Minted(value, digest(value), value[: len(prefix) + 4])


def use_due(last_used_at: datetime | None) -> bool:
    """Whether a token last noted at ``last_used_at`` is due another note:
    never noted, or not for ``NOTED_EVERY``."""
    return last_used_at is None or utcnow() - last_used_at >= NOTED_EVERY


def digest(value: str) -> str:
    """What is kept of a token, and looked up by."""
    return hashlib.sha256(value.encode()).hexdigest()
