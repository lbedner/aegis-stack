"""What something announced (``app.core.series_changes``), for the tests of
whatever saves what an open page shows."""

from collections.abc import Awaitable

from app.core import series


async def announced(change: Awaitable[object]) -> set[str]:
    """The names ``change`` announced, once it is made."""
    store = series.get_store()
    since = await store.mark()
    await change
    return (await store.announced(since, wait=0.01))[1]
