"""A collection embedded again from nothing, with the old one kept until
the new one is in: another model's vectors cannot be added to, so the old
collection is set aside (renamed, by ``ASIDE``), a new one made in its
place, and the old one then goes, or comes back if that failed.

A process killed in between leaves one set aside; ``recover`` puts that
right the next time the collection is checked."""

import asyncio
from typing import TYPE_CHECKING

from chromadb.errors import NotFoundError

from app.core.log import logger

if TYPE_CHECKING:
    from .vectorstore import VectorStoreManager

ASIDE = ".replaced"


async def aside(store: "VectorStoreManager", name: str) -> None:
    """``name`` set aside, so it can be made anew."""
    collection = await store._open(name)
    await asyncio.to_thread(collection.modify, name=name + ASIDE)


async def settle(store: "VectorStoreManager", name: str, *, replaced: bool) -> None:
    """The end of embedding again: with ``replaced``, the one set aside
    goes; without, what was made in its place goes and it comes back."""
    if replaced:
        await store.delete_collection(name + ASIDE)
        return
    await store.delete_collection(name)
    collection = await store._open(name + ASIDE)
    await asyncio.to_thread(collection.modify, name=name)


async def recover(store: "VectorStoreManager", name: str) -> None:
    """One set aside and never settled (the process died): it comes back
    when nothing was made in its place, and goes when something was."""
    try:
        left = await store._open(name + ASIDE)
    except NotFoundError:
        return
    try:
        await store._open(name)
    except NotFoundError:
        logger.warning("rag.replacing.restored", collection=name)
        await asyncio.to_thread(left.modify, name=name)
        return
    logger.warning("rag.replacing.dropped", collection=name + ASIDE)
    await store.delete_collection(name + ASIDE)
