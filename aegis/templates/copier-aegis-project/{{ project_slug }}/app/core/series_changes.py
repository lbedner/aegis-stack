"""Something changing, as it happens: what a live view waits on in place
of reading on a timer. A name is announced (``SeriesStore.announce``: a
Redis stream where the stack has Redis, so every process hears it), and
``changes`` gives the names announced as they come.

``series.sample`` announces a sampler whose reading differs from the one
kept; whatever saves a row announces it (``announce``) once it has
committed. Only the name is said, never what changed: what hears it reads
again.
"""

import asyncio
from collections.abc import AsyncGenerator, Collection
import time

from app.core import series
from app.core.cache import CACHE_ERRORS
from app.core.log import logger
from app.core.redis_streams import START

# One wait for the next change: under the store's socket timeout.
WAIT_SECONDS = 1.0
# How long a page that follows something waits with nothing heard before it
# reads again: a stack without Redis does not hear its other processes.
RECHECK_SECONDS = 15.0


async def announce(name: str) -> None:
    """``name`` changed, and is saved: said to whatever waits on it. A
    store that does not answer is logged, never the save's failure: what
    waits reads again by itself (``RECHECK_SECONDS``)."""
    try:
        await series.get_store().announce(name)
    except CACHE_ERRORS as exc:
        logger.warning("A change was not announced", name=name, error=str(exc))


async def mark() -> str:
    """Where the changes stand now: taken before a view first reads, so
    none after that read is missed. The start, where the store does not
    answer: a change too many is a read, one too few is a stale page."""
    try:
        return await series.get_store().mark()
    except CACHE_ERRORS as exc:
        logger.warning("Changes not marked", error=str(exc))
        return START


async def changes(
    names: Collection[str],
    since: str,
    also: Collection[str] = (),
    recheck: float | None = None,
    rest: float = 0.0,
) -> AsyncGenerator[set[str]]:
    """Each time any of ``names`` or ``also`` is announced: which.
    ``names`` are samplers, watched (sampled every tick) while this is
    awaited, as a view that reads them on a timer keeps them; ``also`` are
    only heard: samplers left at the pace they have, and whatever is saved.
    None of them, given ``recheck``, once that many seconds pass with
    nothing heard. At least ``rest`` seconds lie between two, and what is
    announced meanwhile is part of the later one, so a burst is one read. A
    cache that does not answer is waited out: the next change is still
    heard."""
    heard, renewed = set(names) | set(also), float("-inf")
    last = time.monotonic()
    while True:
        found: set[str] = set()
        try:
            if time.monotonic() - renewed >= series.WATCH_SECONDS / 3:
                for name in names:
                    await series.watch(name)
                renewed = time.monotonic()
            since, said = await series.get_store().announced(since, WAIT_SECONDS)
            found = said & heard
        except CACHE_ERRORS as exc:
            logger.warning("No change heard: the cache did not answer", error=str(exc))
            await asyncio.sleep(WAIT_SECONDS)
        if found or (recheck is not None and time.monotonic() - last >= recheck):
            if (left := last + rest - time.monotonic()) > 0:
                await asyncio.sleep(left)
                since = await mark()
            last = time.monotonic()
            yield found
