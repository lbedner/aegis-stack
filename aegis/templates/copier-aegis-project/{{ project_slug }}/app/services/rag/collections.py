"""The knowledge index's collections with their chunk and file counts:
the one home of those reads, for the health check, the Overseer, the CLI,
the API and the aggregate."""

from collections.abc import Sequence

from app.core.key_family import KeyFamily

from .config import get_rag_service
from .models import CollectionInfo
from .vectorstore import EmbedderChangedError

FILES_KEEP = 60
FILES_KEY = "rag:files:{name}"
REDIS_KEYS = (
    KeyFamily(
        FILES_KEY.format(name="*"),
        "string",
        "Collection files",
        "A collection's files as its drawer listed them, kept a minute for "
        "the folders opened",
        "RAG",
        db="CACHE_REDIS_DB",
    ),
)


async def issues(collections: Sequence[str] | None = None) -> list[str]:
    """Everything wrong with the index: its configuration, an embedder
    that is not there to ask, and each of ``collections`` (all of them
    when None) that another model embedded, which will not be searched
    until it is re-indexed."""
    service = get_rag_service()
    found = service.validate_service()
    if problem := await service.vectorstore.problem():
        found.append(problem)
    if collections is None:
        collections = await service.list_collections()
    for name in collections:
        try:
            await service.vectorstore.check(name)
        except EmbedderChangedError as e:
            found.append(str(e))
    return found


async def collection_info(name: str) -> CollectionInfo | None:
    """One collection's counts; None when there is no such collection."""
    return await get_rag_service().vectorstore.get_collection_info(name)


async def collection_stats() -> list[CollectionInfo]:
    """Every collection's counts, skipping one removed between the listing
    and its read."""
    names = await get_rag_service().list_collections()
    stats = [await collection_info(n) for n in names]
    return [s for s in stats if s]
