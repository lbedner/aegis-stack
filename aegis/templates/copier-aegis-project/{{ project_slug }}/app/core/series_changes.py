"""A sampler's reading changing, as it happens: what a live view waits on
in place of reading on a timer. ``series.sample`` announces a reading that
differs from the one kept (``SeriesStore.announce``: a Redis stream where
the stack has Redis, so every process hears it); ``changes`` gives the
samplers announced as they come, kept at full pace while it is read.
"""

import asyncio
from collections.abc import AsyncIterator, Collection
import time

from app.core import series
from app.core.cache import CACHE_ERRORS
from app.core.log import logger

# One wait for the next change: under the store's socket timeout.
WAIT_SECONDS = 1.0


async def mark() -> str:
    """Where the changes stand now: taken before a view first reads, so
    none after that read is missed."""
    return await series.get_store().mark()


async def changes(
    names: Collection[str], since: str, also: Collection[str] = ()
) -> AsyncIterator[set[str]]:
    """Each time any of the samplers ``names`` or ``also`` is read anew and
    differs from before: which. ``names`` are watched (sampled every tick)
    while this is awaited, as a view that reads them on a timer keeps them;
    ``also`` are only heard, left at the pace they have. A cache that does
    not answer is waited out: the next change is still heard."""
    heard, renewed = set(names) | set(also), float("-inf")
    while True:
        try:
            if time.monotonic() - renewed >= series.WATCH_SECONDS / 3:
                for name in names:
                    await series.watch(name)
                renewed = time.monotonic()
            since, said = await series.get_store().announced(since, WAIT_SECONDS)
        except CACHE_ERRORS as exc:
            logger.warning("No change heard: the cache did not answer", error=str(exc))
            await asyncio.sleep(WAIT_SECONDS)
            continue
        if found := said & heard:
            yield found
