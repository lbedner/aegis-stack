"""The knowledge index's collections with their chunk and file counts:
the one home of those reads, for the health check, the Overseer, the CLI,
the API and the aggregate."""

from collections.abc import Sequence

from app.core.key_family import KeyFamily
from app.core.log import logger

from .config import get_rag_service
from .models import CollectionInfo, SearchResult
from .service import SearchError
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


async def search_or_why(
    question: str, collections: Sequence[str], top_k: int | None = None
) -> tuple[list[SearchResult], str | None]:
    """The passages of ``collections`` nearest ``question`` and, where
    there are none, what is wrong if anything is (the search failing, or
    ``issues``): nothing found may be nothing searched."""
    try:
        found = await get_rag_service().search_scoped(question, collections, top_k)
    except SearchError as e:
        logger.warning("rag.search_or_why.failed", error=str(e))
        return [], str(e)
    if found:
        return found, None
    try:
        return [], " ".join(await issues(collections)) or None
    except Exception as e:  # the store itself failing: said, never raised
        logger.warning("rag.search_or_why.unchecked", error=str(e))
        return [], f"The knowledge index could not be checked: {e}"


async def collection_info(name: str) -> CollectionInfo | None:
    """One collection's counts; None when there is no such collection."""
    return await get_rag_service().vectorstore.get_collection_info(name)


async def collection_stats() -> list[CollectionInfo]:
    """Every collection's counts, skipping one removed between the listing
    and its read."""
    names = await get_rag_service().list_collections()
    stats = [await collection_info(n) for n in names]
    return [s for s in stats if s]
