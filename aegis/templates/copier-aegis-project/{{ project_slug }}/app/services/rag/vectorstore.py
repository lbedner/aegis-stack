"""ChromaDB vector store for the RAG service.

The store takes vectors and never embeds: ``embedders`` builds whatever
does, and a question is embedded here before Chroma is asked. Each
collection records who embedded it (``EMBEDDER`` in its metadata), and one
embedded by another model is refused, not searched: its neighbours would
be wrong.
"""

import asyncio
from collections import Counter
from collections.abc import Callable, Collection
from datetime import datetime
from pathlib import Path
from typing import Any

import chromadb
from chromadb.config import Settings as ChromaSettings
from chromadb.errors import NotFoundError

from app.core import secrets
from app.core.log import logger

from . import embedders, replacing
from .embedders import EMBEDDER, Embedder, made_by
from .models import (
    CollectionInfo,
    Document,
    Embedded,
    IndexedFile,
    IndexStats,
    SearchResult,
)
from .shaping import build_where_clause, deduplicate_results, prepare
from .uploads import check_name


class VectorStoreError(Exception):
    """Base exception for vector store errors."""

    pass


class CollectionNotFoundError(VectorStoreError):
    """Raised when a collection is not found."""

    pass


class EmbedderChangedError(VectorStoreError, ValueError):
    """A collection was embedded by another model than the one set now: a
    ValueError too, as every refusal of what was asked is."""

    def __init__(self, collection: str, was: str, now: str) -> None:
        super().__init__(
            f"{collection} was embedded with {was}; embeddings are now "
            f"{now}. Reindex {collection} to search or add to it."
        )



class VectorStoreManager:
    """Manages ChromaDB collections and operations."""

    def __init__(
        self,
        persist_directory: str = "./data/chromadb",
        embedder: Embedder | None = None,
        api_key: str | None = None,
        model_cache_dir: str | None = None,
    ):
        """``embedder`` is who embeds (the in-process default when None);
        ``api_key`` its key from the settings, when it has one;
        ``model_cache_dir`` where a local model is cached (None = the
        system default)."""
        self.persist_directory = Path(persist_directory)
        self.embedder = embedder or Embedder.of(embedders.IN_PROCESS, None)
        self.api_key = api_key
        self.model_cache_dir = model_cache_dir
        self._client: chromadb.ClientAPI | None = None
        self._embedding_function: Any = None
        # The key the cached embedding function was built with.
        self._embedding_key: str | None = None
        # Threads a local model embeds with: one CPU left for a server's own
        # work by default; a worker, with nothing else waiting, sets all.
        self.threads: int | None = None
        # One embedding call at a time in this process (``embed``), and one
        # load of the model however many ask for it at once (``_embedding``).
        self._embedding_lock = asyncio.Lock()
        self._loading = asyncio.Lock()

    @property
    def client(self) -> chromadb.ClientAPI:
        """Get or create ChromaDB client (lazy initialization)."""
        if self._client is None:
            self.persist_directory.mkdir(parents=True, exist_ok=True)

            self._client = chromadb.PersistentClient(
                path=str(self.persist_directory),
                settings=ChromaSettings(
                    anonymized_telemetry=False,
                    allow_reset=True,
                ),
            )
            logger.debug(
                "vectorstore.initialized",
                persist_directory=str(self.persist_directory),
            )

        return self._client

    async def _key(self) -> str | None:
        """The embedder's key, read now (the settings, then the secrets
        store), so one saved while the app runs is used: OpenAI's, a model
        server's, or the Hugging Face token a local model downloads with."""
        if self.embedder.in_process:
            return await secrets.get("HF_TOKEN")
        if self.api_key or not self.embedder.is_openai:
            return self.api_key
        return await secrets.get("OPENAI_API_KEY")

    async def _embedding(self) -> embedders.Embed:
        """The embedding function, built once and again when its key
        changes. Built in a thread: loading a local model takes seconds,
        and the server answers everything else meanwhile."""
        key = await self._key()
        async with self._loading:
            if self._embedding_function is None or key != self._embedding_key:
                self._embedding_function = await asyncio.to_thread(
                    self._create_embedding_function, key
                )
                self._embedding_key = key
        return self._embedding_function

    def _create_embedding_function(self, key: str | None) -> embedders.Embed:
        return embedders.build(
            self.embedder, key, cache_dir=self.model_cache_dir, threads=self.threads
        )

    async def problem(self) -> str | None:
        """What stops the embedder embedding, or None (``embedders.problem``)."""
        return await embedders.problem(self.embedder, await self._key())

    def _other(self, collection: Any) -> str | None:
        """Who embedded ``collection``, when it was not who embeds now."""
        was = made_by(collection)
        return was if was and was != self.embedder.name else None

    def _check(self, collection: Any, name: str) -> None:
        """EmbedderChangedError when ``collection`` was embedded by another."""
        if was := self._other(collection):
            raise EmbedderChangedError(name, was, self.embedder.name)

    async def _open(self, collection_name: str) -> Any:
        """``collection_name`` opened for what embeds nothing (counting,
        listing, removing, storing vectors embedded already), so the model
        is never loaded for it. NotFoundError when it is not there."""
        return await asyncio.to_thread(self.client.get_collection, name=collection_name)

    async def add_documents(
        self,
        documents: list[Document],
        collection_name: str,
        metadata_fields: list[str] | None = None,
        progress_callback: Callable[[int, int, int], None] | None = None,
    ) -> IndexStats:
        """Embed ``documents`` here and store them (upsert, by deterministic
        ids: indexing a file again replaces its chunks); ``progress_callback``
        (batch, batches, chunks) as each stored batch lands."""
        check_name(collection_name)  # before the embedding, not after it
        await self.check(collection_name)
        embedded = await self.embed(documents, metadata_fields)
        return await self.store(embedded, collection_name, progress_callback)

    async def embed(
        self, documents: list[Document], metadata_fields: list[str] | None = None
    ) -> Embedded:
        """Chunks to vectors, by the configured model: the slow part, run one
        call at a time in this process (each already spreads over every CPU
        it may use, so two at once only fight). Stores nothing: a worker's
        half, or this process's when there is no worker."""
        prepared = prepare(documents, metadata_fields)
        if not prepared.texts:
            return prepared
        vectors = await self._vectors(prepared.texts)
        return prepared.model_copy(
            update={"vectors": vectors, "embedder": self.embedder.name}
        )

    async def question(self, query: str) -> list[float]:
        """``query``'s vector: embedded once for every collection asked."""
        return (await self._vectors([query], question=True))[0]

    async def _vectors(
        self, texts: list[str], question: bool = False
    ) -> list[list[float]]:
        model = await self._embedding()
        async with self._embedding_lock:
            return await asyncio.to_thread(model, texts, question)

    async def store(
        self,
        embedded: Embedded,
        collection_name: str,
        progress_callback: Callable[[int, int, int], None] | None = None,
    ) -> IndexStats:
        """Store chunks embedded already (here or by a worker), in batches of
        500, embedding nothing: the one writer's half, quick. EmbedderChangedError
        for a collection another model embedded; VectorStoreError for chunks
        another embedded (a worker on other settings, or older code)."""
        check_name(collection_name)
        if embedded.ids and embedded.embedder != self.embedder.name:
            was = embedded.embedder or "an older version"
            raise VectorStoreError(
                f"These chunks were embedded with {was}; embeddings are now "
                f"{self.embedder.name}. Restart the worker so it embeds as "
                "this process does."
            )
        start_time = asyncio.get_event_loop().time()
        try:
            collection = await self._open(collection_name)
            self._check(collection, collection_name)
        except NotFoundError:
            # A new collection records who embeds it, and no embedding
            # function of Chroma's: the store is only ever handed vectors.
            collection = await asyncio.to_thread(
                self.client.create_collection,
                name=collection_name,
                metadata={"hnsw:space": "cosine", EMBEDDER: self.embedder.name},
                embedding_function=None,
            )
        size = 500
        batches = (len(embedded.ids) + size - 1) // size
        for n, at in enumerate(range(0, len(embedded.ids), size)):
            end = min(at + size, len(embedded.ids))
            await asyncio.to_thread(
                collection.upsert,
                ids=embedded.ids[at:end],
                documents=embedded.texts[at:end],
                metadatas=embedded.metadatas[at:end],  # type: ignore[arg-type]
                embeddings=embedded.vectors[at:end],  # type: ignore[arg-type]
            )
            if progress_callback:
                progress_callback(n + 1, batches, end)
        duration_ms = (asyncio.get_event_loop().time() - start_time) * 1000
        stats = IndexStats(
            collection_name=collection_name,
            documents_added=len(embedded.ids),
            total_documents=await asyncio.to_thread(collection.count),
            duration_ms=duration_ms,
            chunk_ids=embedded.ids,
        )
        logger.debug(
            "vectorstore.store",
            collection=collection_name,
            count=len(embedded.ids),
            duration_ms=round(duration_ms, 2),
        )
        return stats

    async def remove_by_source(
        self,
        collection_name: str,
        sources: list[str],
        keep: Collection[str] = (),
    ) -> int:
        """Remove every chunk of each of ``sources`` (files) but ``keep``
        (ids just stored over, the same ids, so a file read again loses
        only the chunks past its new end), in one call; the number removed."""
        try:
            collection = await self._open(collection_name)
        except NotFoundError:
            logger.warning(
                "vectorstore.collection_not_found",
                collection=collection_name,
            )
            return 0

        # Their ids only: the chunks' text and metadata are not needed.
        results = await asyncio.to_thread(
            collection.get, where={"source": {"$in": sources}}, include=[]
        )

        ids = [i for i in results["ids"] if i not in keep]
        if not ids:
            logger.debug(
                "vectorstore.remove_by_source.no_matches",
                collection=collection_name,
                sources=len(sources),
            )
            return 0

        # Delete the matching documents
        await asyncio.to_thread(collection.delete, ids=ids)

        logger.debug(
            "vectorstore.remove_by_source",
            collection=collection_name,
            sources=len(sources),
            count=len(ids),
        )

        return len(ids)

    async def list_indexed_files(
        self,
        collection_name: str,
    ) -> list[IndexedFile]:
        """
        List all unique source files indexed in a collection, each with
        its chunk count, when it was last indexed and what it is.

        Args:
            collection_name: Target collection
        """
        try:
            collection = await self._open(collection_name)
        except NotFoundError:
            return []

        # Every chunk's metadata, never its text
        results = await asyncio.to_thread(collection.get, include=["metadatas"])

        # Group by source: its chunks, its latest stamp, its type.
        chunks: Counter[str] = Counter()
        latest: dict[str, str] = {}
        kinds: dict[str, str] = {}
        for meta in results["metadatas"] or []:
            source = str(meta.get("source", "unknown"))
            chunks[source] += 1
            if stamp := meta.get("indexed_at"):
                latest[source] = max(latest.get(source, ""), str(stamp))
            if kind := meta.get("file_type"):
                kinds[source] = str(kind)

        return [
            IndexedFile(
                source=source,
                chunks=count,
                indexed_at=datetime.fromisoformat(latest[source])
                if source in latest
                else None,
                content_type=kinds.get(source),
            )
            for source, count in sorted(chunks.items())
        ]

    async def search(
        self,
        query: str,
        collection_name: str,
        top_k: int = 5,
        filter_metadata: dict[str, Any] | None = None,
        dedupe: bool = True,
        vector: list[float] | None = None,
    ) -> list[SearchResult]:
        """
        Search for relevant documents.

        Args:
            query: Search query text
            collection_name: Collection to search
            top_k: Number of results
            filter_metadata: Optional metadata filter
            dedupe: Remove near-duplicate results (default: True)

        Returns:
            list[SearchResult]: Ranked results with scores
        """
        try:
            collection = await self._open(collection_name)
        except NotFoundError:
            logger.warning(
                "vectorstore.collection_not_found",
                collection=collection_name,
            )
            return []
        self._check(collection, collection_name)

        # Build ChromaDB where clause
        where = None
        if filter_metadata:
            where = build_where_clause(filter_metadata)

        # Query for more results if deduping (to ensure enough unique results)
        query_k = top_k * 3 if dedupe else top_k

        # Query collection
        results = await asyncio.to_thread(
            collection.query,
            query_embeddings=[vector or await self.question(query)],  # type: ignore[arg-type]
            n_results=query_k,
            where=where,
            include=["documents", "metadatas", "distances"],
        )

        # Convert to SearchResult objects
        search_results: list[SearchResult] = []

        if results["documents"] and results["documents"][0]:
            for i, doc_text in enumerate(results["documents"][0]):
                # ChromaDB returns distance, convert to similarity score
                distance = results["distances"][0][i] if results["distances"] else 0.0
                # For cosine distance, similarity = 1 - distance
                # But distance can be > 1 for non-normalized vectors
                score = max(0.0, min(1.0, 1.0 - distance))

                result = SearchResult(
                    content=doc_text,
                    metadata=results["metadatas"][0][i] if results["metadatas"] else {},
                    score=score,
                    rank=i + 1,
                )
                search_results.append(result)

        # Deduplicate by content fingerprint
        if dedupe and search_results:
            search_results = deduplicate_results(search_results, top_k)

        logger.debug(
            "vectorstore.search",
            collection=collection_name,
            query_length=len(query),
            results=len(search_results),
        )

        return search_results

    async def delete_collection(self, collection_name: str) -> bool:
        """Delete a collection."""
        try:
            await asyncio.to_thread(
                self.client.delete_collection,
                name=collection_name,
            )
            logger.debug("vectorstore.delete_collection", collection=collection_name)
            return True
        except NotFoundError:
            return False

    async def list_collections(self) -> list[str]:
        """Every collection's name, but one set aside while it is embedded
        again: that is the same collection, not another."""
        collections = await asyncio.to_thread(self.client.list_collections)
        return [c.name for c in collections if not c.name.endswith(replacing.ASIDE)]

    async def get_collection_info(self, collection_name: str) -> CollectionInfo | None:
        """Get information about a collection including document count."""
        try:
            collection = await self._open(collection_name)
            count = await asyncio.to_thread(collection.count)

            # Get unique document count from metadata sources
            results = await asyncio.to_thread(collection.get, include=["metadatas"])
            unique_sources: set[str] = set()
            for meta in results.get("metadatas") or []:
                if meta and "source" in meta:
                    unique_sources.add(meta["source"])

            return CollectionInfo(
                name=collection_name,
                count=count,
                doc_count=len(unique_sources),
                metadata=collection.metadata or {},
                embedder=made_by(collection),
                stale=self._other(collection) is not None,
            )
        except NotFoundError:
            return None

    async def check(self, collection_name: str) -> None:
        """EmbedderChangedError when ``collection_name`` is there and was
        embedded by another; first, one left set aside by a re-embedding
        that never ended is put right (``replacing.recover``)."""
        await replacing.recover(self, collection_name)
        try:
            self._check(await self._open(collection_name), collection_name)
        except NotFoundError:
            return
