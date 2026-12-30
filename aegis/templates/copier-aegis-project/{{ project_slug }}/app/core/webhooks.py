"""What an outside system says happened, and who in the app is told.

One door (``POST /api/v1/webhooks/<source>``) for every ``Source``. An event
says only that something happened, and where: whoever listens reads it again
for itself, so one that never comes, comes twice or comes late leaves nothing
wrong. A part listens by declaring ``LISTENERS`` in its ``event_hooks.py``,
found on disk (``app.core.discovery``), a plugin's too; the source it names
is served from then on. The work is a worker's task, or, with no worker, done
here once the sender has its answer.
"""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import cache
import hashlib
import hmac
from typing import Any

from app.core import schedule
from app.core.cache import get_cache, unless_down
from app.core.concurrency import background
from app.core.discovery import declared_by_parts
from app.core.key_family import KeyFamily
from app.core.log import logger

# How long an event is known by its id, and dropped if it comes again: as long
# as GitHub lets one be sent again.
KNOWN_SECONDS = 3 * 86_400
_KEY = "webhook:"
REDIS_KEYS = (
    KeyFamily(
        f"{_KEY}*",
        "string",
        "Webhooks",
        "Events already taken, by the id their sender gave them",
        "Webhooks",
        db="CACHE_REDIS_DB",
        holds="event",
    ),
)

Headers = Mapping[str, str]  # their names in lower case


@dataclass(frozen=True)
class Event:
    """``name`` happened at ``place``, both as its source calls them
    (``issues`` at ``acme/app``). ``id`` is the sender's own for it, the same
    when it is sent again."""

    id: str
    name: str
    place: str
    source: str = ""  # its name, set as it is taken


@dataclass(frozen=True)
class Source:
    """An outside system that sends events. ``genuine(secret, headers, body)``
    says whether one is really from it, given ``secret``'s value (a ``Secret``
    in the module's ``SECRETS``); ``read`` makes the event of it, a ``ValueError`` where it is
    none."""

    name: str
    secret: str
    genuine: Callable[[str, Headers, bytes], bool]
    read: Callable[[Headers, bytes], Event]


@dataclass(frozen=True)
class Listener:
    """A part's work when ``source`` sends one of ``names``. ``find`` gives
    what of the part's it is about (ids), looked up while the sender waits;
    ``each`` does one of them, as a task named after it, which listeners may
    share."""

    source: Source
    names: frozenset[str]
    find: Callable[[Event], Awaitable[list[Any]]]
    each: Callable[[Any], Awaitable[Any]]
    timeout: int | None = None
    app_service: str | None = None

    async def run(self, item: Any) -> Any:
        return await schedule.as_service(self.app_service, self.each(item))

    @property
    def handed_to(self) -> str:
        return self.each.__name__

    @property
    def work(
        self,
    ) -> tuple[Callable[..., Awaitable[Any]], Callable[..., Awaitable[Any]]]:
        return self.each, self.run


def signed(header: str) -> Callable[[str, Headers, bytes], bool]:
    """A ``Source.genuine``: ``header`` (in lower case) holds the body's
    HMAC-SHA256 under the secret, in hex (``sha256=`` before it or not),
    compared in constant time."""

    def genuine(secret: str, headers: Headers, body: bytes) -> bool:
        real = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        said = headers.get(header, "").removeprefix("sha256=")
        # Bytes: a header may hold what ``compare_digest`` refuses as text.
        return hmac.compare_digest(real.encode(), said.encode())

    return genuine


@cache
def listeners() -> tuple[Listener, ...]:
    """Every part's ``LISTENERS``, once per process: declarations are code."""
    return tuple(
        replace(listener, app_service=owner)
        for owner, declared in declared_by_parts("event_hooks", "LISTENERS")
        for listener in declared
    )


def source_named(name: str) -> Source | None:
    """The source someone listens to by that name."""
    return next((x.source for x in listeners() if x.source.name == name), None)


async def take(source: Source, event: Event) -> int:
    """Hand ``source``'s event to whoever listens for it: how many pieces of
    work it came to, none for a repeat. Where it could not be handed on it
    raises, and is no repeat when sent again."""
    event = replace(event, source=source.name)
    heard = [
        x for x in listeners() if x.source.name == source.name and event.name in x.names
    ]
    if not heard or not await _is_new(event):
        return 0
    handed = 0
    try:
        for listener in heard:
            for item in await listener.find(event):
                await _hand(listener, item)
                handed += 1
    except Exception:
        await unless_down(
            get_cache().invalidate(_key(event)), "Webhook kept as a repeat"
        )
        raise
    logger.info(
        "Webhook taken", source=event.source, event_name=event.name, handed=handed
    )
    return handed


def _key(event: Event) -> str:
    return f"{_KEY}{event.source}:{event.id}"


async def _is_new(event: Event) -> bool:
    """Whether it has not been taken before. A cache that does not answer
    lets it in: a repeat costs a read, a dropped event is lost."""
    claimed = await unless_down(
        get_cache().claim(_key(event), ttl=KNOWN_SECONDS),
        "Webhook not checked for a repeat",
    )
    return claimed is not False


async def _hand(listener: Listener, item: Any) -> None:
    """One piece of work, queued for the worker; with none, begun here and
    not waited for."""
    if not schedule.QUEUED:
        background(listener.run(item)).set_name(listener.handed_to)
        return
    from app.components.worker.pools import enqueue_task
    from app.core.constants import QueueName

    await enqueue_task(listener.handed_to, QueueName.SYSTEM, item)
