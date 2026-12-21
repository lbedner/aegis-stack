"""A Redis stream read on from where its reader left off: what a pushed
SSE feed waits on (the worker's events, the error notifications, the
samplers' changed readings), so a view is sent again as something
happens, with no timer. Each takes the client's own call, so a store that
guards its calls passes its guarded one.
"""

from collections.abc import Awaitable, Callable
from typing import Any

# Before every entry: where a reader of a stream with none starts.
START = "0-0"


def decoded(value: Any) -> str:
    """A reply from a client without ``decode_responses`` as text."""
    return value.decode() if isinstance(value, bytes) else str(value)


async def newest(xrevrange: Callable[..., Awaitable[Any]], stream: str) -> str:
    """The id of ``stream``'s last entry (``START`` with none): where a
    reader that wants only what comes after now starts."""
    found = await xrevrange(stream, count=1)
    return decoded(found[0][0]) if found else START


async def after(
    xread: Callable[..., Awaitable[Any]],
    stream: str,
    cursor: str,
    *,
    block: int,
    count: int = 256,
) -> tuple[str, list[Any]]:
    """``stream``'s entries after ``cursor`` (``(id, fields)``, oldest
    first), waiting up to ``block`` milliseconds for the first; with the
    cursor to read on from, ``cursor`` itself where none came."""
    found = await xread({stream: cursor}, count=count, block=block)
    entries = found[0][1] if found else []
    return (decoded(entries[-1][0]) if entries else cursor), entries
