"""Chroma-shaped in, Chroma-shaped out.

Chunks prepared for the store (``prepare``: ids, texts, metadata), metadata
coercion, the where clause, and collapsing several chunks of one document
down to its best hit. None of it touches the store, so none of it needs
the manager.
"""

from collections.abc import Iterable
from typing import Any

from app.core.time import utcnow

from .ids import generate_chunk_id
from .models import Document, Embedded, SearchResult


def found(hits: Any) -> dict[str, SearchResult]:
    """A Chroma query's hits by chunk id, each scored by how near it is:
    cosine distance to similarity, held to 0 to 1 (a distance can pass 1
    for vectors that are not normalized). ``ranked`` says their ranks."""
    if not hits["ids"] or not hits["ids"][0]:
        return {}
    return {
        chunk: SearchResult(
            content=text,
            metadata=metadata or {},
            score=max(0.0, min(1.0, 1.0 - distance)),
            rank=1,
        )
        for chunk, text, metadata, distance in zip(
            hits["ids"][0],
            hits["documents"][0],
            hits["metadatas"][0],
            hits["distances"][0],
            strict=True,
        )
    }


def _order(result: SearchResult) -> tuple[int, float]:
    return (-len(result.matched), -result.score)


def ranked(results: Iterable[SearchResult]) -> list[SearchResult]:
    """``results`` in the one order a search has, each told its rank: what
    holds more of the names the question spelled out first
    (``keywords``), then the nearest."""
    ordered = sorted(results, key=_order)
    for rank, result in enumerate(ordered, 1):
        result.rank = rank
    return ordered


def deduplicate_results(results: list[SearchResult], top_k: int) -> list[SearchResult]:
    """The best ``top_k`` of ``results``, one per place in a file: chunks
    of the same source and start line are one, whatever small differences
    their text has, and the one ``ranked`` first is kept."""
    kept: dict[str, SearchResult] = {}
    for result in results:
        metadata = result.metadata
        place = f"{metadata.get('source', '')}:{metadata.get('start_line', 0)}"
        if place not in kept or _order(result) < _order(kept[place]):
            kept[place] = result
    return ranked(kept.values())[:top_k]


def clean_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Clean metadata for ChromaDB compatibility."""
    clean: dict[str, Any] = {}
    for key, value in metadata.items():
        if isinstance(value, str | int | float | bool):
            clean[key] = value
        elif value is None:
            continue
        else:
            # Convert other types to string
            clean[key] = str(value)
    return clean


def build_where_clause(filter_metadata: dict[str, Any]) -> dict[str, Any]:
    """Build ChromaDB where clause from filter."""
    # Simple equality filter
    if len(filter_metadata) == 1:
        key, value = next(iter(filter_metadata.items()))
        return {key: value}

    # Multiple conditions with AND
    conditions = []
    for key, value in filter_metadata.items():
        conditions.append({key: value})

    return {"$and": conditions}


def prepare(documents: list[Document], fields: list[str] | None = None) -> Embedded:
    """Chunks as the store keeps them, not yet embedded: each one's id (by
    its source and place in it, so indexing a file again replaces its
    chunks), text, and metadata (only ``fields``, given them; when it was
    indexed, always: what the index holds and since when is its own)."""
    indexed_at = utcnow().isoformat()
    ids, texts, metadatas = [], [], []
    for i, doc in enumerate(documents):
        source = doc.metadata.get("source", f"unknown_{i}")
        ids.append(generate_chunk_id(source, doc.metadata.get("chunk_index", i)))
        texts.append(doc.content)
        kept = {k: v for k, v in doc.metadata.items() if not fields or k in fields}
        metadatas.append(clean_metadata({**kept, "indexed_at": indexed_at}))
    return Embedded(ids=ids, texts=texts, metadatas=metadatas)
