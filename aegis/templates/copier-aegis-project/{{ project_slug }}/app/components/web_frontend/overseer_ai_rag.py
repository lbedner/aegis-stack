"""The Overseer AI page's RAG sections.

Knowledge: how the index is set up (embeddings, chunking, where it lives,
anything misconfigured) and what it holds, each collection's files in the
drawer. Filled from here: a new collection, parts of this app picked (the
twin knows their code) and files uploaded, a source removed, one or every
source re-indexed, the collection deleted. Search: ask the index a question and
see the ranked chunks it hands back, the quickest way to see what an agent
retrieves. A window onto the RAG service as it is (plain vector search),
through the backend's one ``rag_service``. File-based (Chroma), so offered
whenever RAG is installed, database or not.
"""

import asyncio
from collections.abc import AsyncIterator
import os.path
from pathlib import PurePosixPath
from typing import Any

from app.core.cache import CacheService
from app.core.formatting import counted

from .overseer_ai_common import PARTIALS, section_url
from .overseer_code import file_url
from .overseer_live import job_frames, job_state
from .rendering import drawer_state, hx_dialog, hx_drawer, hx_post, with_query

COLLECTION_PARAM = "collection"
SOURCES_URL = f"{PARTIALS}/sources"  # where the sources dialog posts
TOP_K_CHOICES = (3, 5, 10, 20)


def _service() -> Any:
    """The RAG service, imported when used: this module ships wherever the
    Overseer does, RAG or not."""
    from app.services.rag.config import get_rag_service

    return get_rag_service()


async def collection_stats() -> list[Any]:
    """Every collection's counts (``rag.collections``), each a
    ``CollectionInfo``."""
    from app.services.rag.collections import collection_stats as every

    return await every()


async def service_status() -> tuple[dict[str, Any], list[str]]:
    """The index's configuration, and what is wrong with it (a collection
    another model embedded says so in its own row)."""
    from app.services.rag.collections import issues

    return _service().get_service_status(), await issues(())


def _embedded(collection: Any) -> dict[str, Any] | None:
    """Who embedded ``collection``, marked when it is not who embeds now."""
    if not collection.embedder:
        return None
    if not collection.stale:
        return {"label": collection.embedder}
    return {"label": collection.embedder, "tone": "warn", "sub": "Re-index to search"}


async def collection_files(name: str) -> list[Any]:
    return await _service().list_files(name)


async def listed(cache: CacheService, name: str, fresh: bool = False) -> list[Any]:
    """``collection_files`` as the drawer last read them: read again when
    it opens (``fresh``), kept for each folder opened after."""
    from app.services.rag.collections import FILES_KEEP, FILES_KEY

    key = FILES_KEY.format(name=name)
    return await cache.read_through(
        key, lambda: collection_files(name), FILES_KEEP, fresh=fresh
    )


async def delete_collection(name: str) -> bool:
    return await _service().delete_collection(name)


async def collection_names() -> list[str]:
    return await _service().list_collections()


async def sources_context(name: str | None) -> dict[str, Any]:
    """The steps to fill a collection (``name``, or a new one): what of this
    app can be known (``rag.knowable``), how big a chunk is (what the size
    estimate divides by), what a name may be, and whether indexing will
    embed on this server's CPU (a local model, no worker to spread it)."""
    from app.services.rag import embedding, knowable
    from app.services.rag.uploads import NAMED, PATTERN

    config = _service().config
    local = config.embedding_provider == "sentence-transformers"
    return {
        "name": name,
        "add_url": SOURCES_URL,
        "knowable": await asyncio.to_thread(knowable.knowable),
        "chunk_size": config.chunk_size,
        "slow": local and not embedding.workers(),
        "named": NAMED,
        "name_pattern": PATTERN,
    }


async def start_adding(
    collection: str,
    uploads: list[tuple[str, bytes]],
    picked: list[str],
    extensions: list[str],
) -> str:
    """Files uploaded, and the parts picked read for ``extensions``, added
    as a background job (``rag.sources``): its id. No type ticked reads no
    part. ValueError for what cannot be, at once."""
    from app.services.rag import sources

    the = await sources.plan(
        collection,
        uploads=uploads,
        parts=picked if extensions else [],
        extensions=extensions,
    )
    return sources.start(the)


async def remove_source(collection: str, source: str) -> Any:
    return await _service().remove_file(source, collection)


async def start_reindex(collection: str, source: str | None = None) -> str:
    """Every source re-indexed (or ``source`` alone), as a background job:
    its id."""
    from app.services.rag import sources

    return sources.start(await sources.held(collection, source))


def last_job(collection: str) -> Any:
    from app.services.rag import sources

    return sources.last_job(collection)


def idle(collection: str) -> None:
    """ValueError while ``collection`` is being indexed (``rag.sources``)."""
    from app.services.rag import sources

    sources.idle(collection)


def job_view(collection: str, job: dict[str, Any]) -> dict[str, Any]:
    """A collection's indexing job as its drawer shows it (``job_state``):
    ended, how many files and chunks, and any it could not read."""
    from app.services.rag import sources

    def ended(done: dict[str, Any]) -> dict[str, Any]:
        said = f"{done.get('files', 0):,} files, {done.get('chunks', 0):,} chunks."
        if unread := done.get("unread") or []:
            said += f" Could not read: {sources.some(unread)}"
            return {"label": said, "tone": "warn"}
        return {"label": said, "tone": "muted"}

    events = f"{PARTIALS}/collections/{collection}/jobs/{job['job_id']}/events"
    return job_state(job, events, "Indexing", ended)


def job_events(collection: str, job_id: str) -> AsyncIterator[str]:
    """A collection's indexing job over SSE (``job_frames``), the last
    state loading the drawer again."""
    drawer = hx_drawer(drawer_url(collection))
    return job_frames(job_id, lambda job: job_view(collection, job), drawer)


def drawer_url(collection: str) -> str:
    return f"{PARTIALS}/collections/{collection}/drawer"


def collection_url(collection: str) -> str:
    """The Knowledge page with ``collection``'s drawer open."""
    return section_url("knowledge", **{COLLECTION_PARAM: collection})


async def search(**query: Any) -> list[Any]:
    return await _service().search(**query)


async def knowledge_context(query: Any) -> dict[str, Any]:
    status, problems = await service_status()
    collections = await collection_stats()
    wanted = query.get(COLLECTION_PARAM) or ""
    return drawer_state(COLLECTION_PARAM, drawer_url(wanted) if wanted else None) | {
        "figures": [
            {"label": "Collections", "value": len(collections)},
            {"label": "Chunks", "value": f"{sum(c.count for c in collections):,}"},
            {
                "label": "Documents",
                "value": f"{sum(c.doc_count for c in collections):,}",
            },
        ],
        "setup": [
            ("Embeddings", status.get("embedding_provider")),
            ("Model", status.get("embedding_model")),
            ("Chunk size", status.get("chunk_size")),
            ("Chunk overlap", status.get("chunk_overlap")),
            ("Results by default", status.get("default_top_k")),
            ("Stored in", status.get("persist_directory")),
            ("Last activity", status.get("last_activity")),
        ],
        "problems": problems,
        "new": hx_dialog(f"{PARTIALS}/collections/new", "data-write"),
        "rows": [
            {
                "name": {"label": c.name, "url": collection_url(c.name)},
                "chunks": c.count,
                "documents": c.doc_count,
                "embedded": _embedded(c),
            }
            for c in collections
        ],
    }


# The files a collection shows with every folder open; past it, shut.
OPEN = 50

Placed = tuple[tuple[str, ...], dict[str, Any]]


def _by_name(named: tuple[str, Any]) -> str:
    return named[0].lower()


def _folder(name: str, path: str, placed: list[Placed]) -> dict[str, Any]:
    """A folder of the tree: its own files, then its folders, each by name
    (any case, as Overseer > Code lists them), and what is anywhere under
    it. ``path`` names it among the collection's folders."""
    inside: dict[str, list[Placed]] = {}
    files: list[tuple[str, dict[str, Any]]] = []
    for parts, row in placed:
        if len(parts) > 1:
            inside.setdefault(parts[0], []).append((parts[1:], row))
            continue
        source = {**row["source"], "path": parts[0], "full": row["source"]["path"]}
        files.append((parts[0], row | {"source": source}))
    chunks = sum(row["chunks"] for _, row in placed)
    return {
        "name": name,
        "path": path,
        "rows": [row for _, row in sorted(files, key=_by_name)],
        "folders": [
            _folder(sub, f"{path}/{sub}", held)
            for sub, held in sorted(inside.items(), key=_by_name)
        ],
        "files": len(placed),
        "label": f"{counted(len(placed), 'file')}, {counted(chunks, 'chunk')}",
    }


def foldered(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """``rows`` as a tree of folders, from each one's recorded path (the
    indexing process's own, which may be no disk of this one's): the
    folders they all share (``under``) dropped, an uploaded file, which
    has none, at the top."""
    split = [PurePosixPath(row["source"]["path"]).parts for row in rows]
    shared = os.path.commonprefix([parts[:-1] for parts in split])
    placed = [
        (tuple(p for p in parts[len(shared) :] if p.strip("/")) or parts[-1:], row)
        for parts, row in zip(split, rows, strict=True)
        if parts
    ]
    under = str(PurePosixPath(*shared)) if shared else ""
    tree = _folder("", "", placed)
    return tree | {"under": under, "open": tree["files"] <= OPEN}


def folder_url(collection: str) -> str:
    return f"{PARTIALS}/collections/{collection}/folder"


def _rows(files: list[Any]) -> list[dict[str, Any]]:
    """Each file's row; what it opens and does is said when it is shown
    (``_shown``)."""
    return [
        {
            "source": {"path": f.source, "url": None},
            "type": f.content_type,
            "chunks": f.chunks,
            "indexed": f.indexed_at,
        }
        for f in files
    ]


def _under(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every row anywhere under a folder."""
    return node["rows"] + [row for sub in node["folders"] for row in _under(sub)]


def _find(node: dict[str, Any], path: str) -> dict[str, Any] | None:
    """The folder ``path`` names (``_folder``'s own), under ``node``."""
    if node["path"] == path:
        return node
    for sub in node["folders"]:
        if f"{path}/".startswith(f"{sub['path']}/"):
            return _find(sub, path)
    return None


async def _shown(name: str, node: dict[str, Any], whole: bool) -> dict[str, Any]:
    """What the folder template draws of ``node``: all of it (``whole``),
    or its own files and its folders' lines. Only the rows drawn are told
    where they open in Overseer > Code (a check on disk each) and what
    their menu does."""
    rows = _under(node) if whole else node["rows"]
    urls = await code_urls([row["source"]["full"] for row in rows])
    removing = f"{PARTIALS}/collections/{name}/sources/remove"
    reindex = f"{PARTIALS}/collections/{name}/reindex"
    for row, url in zip(rows, urls, strict=True):
        full = row["source"]["full"]
        row["source"]["url"] = url
        row["reindex"] = hx_post(with_query(reindex, source=full), "data-write")
        row["remove"] = hx_dialog(with_query(removing, source=full), "data-write")
    return {"name": name, "node": node, "whole": whole, "folders": folder_url(name)}


async def collection_context(cache: CacheService, name: str) -> dict[str, Any] | None:
    """A collection's drawer, or None when the index holds nothing of it
    and none is being made or failed to be (a new one has no collection
    until a batch is in; a deleted one, only its last job's record). A big
    one's folders start shut and empty: each reads its own rows when it
    is first opened (``folder_context``)."""
    job = last_job(name)
    files = await listed(cache, name, fresh=True)
    if not files and not (job and job.status != "done"):
        return None
    tree = foldered(_rows(files))
    return await _shown(name, tree, tree["open"]) | {
        "job": job_view(name, job.as_dict()) if job else None,
        "add": hx_dialog(f"{PARTIALS}/collections/{name}/add", "data-write"),
        "reindex": hx_post(f"{PARTIALS}/collections/{name}/reindex", "data-write"),
        "delete": hx_dialog(
            f"{PARTIALS}/collections/{name}/confirm-delete", "data-write"
        ),
    }


async def folder_context(
    cache: CacheService, name: str, path: str
) -> dict[str, Any] | None:
    """One folder of a big collection, None when it has no such folder:
    whole when it is small itself (no fetch per folder under it), or its
    own files and its folders' lines, of the listing its drawer opened
    with (``listed``)."""
    node = _find(foldered(_rows(await listed(cache, name))), path)
    if node is None:
        return None
    return await _shown(name, node, node["files"] <= OPEN)


async def search_context() -> dict[str, Any]:
    return {
        "collections": [{"id": n, "name": n} for n in await collection_names()],
        "top_k": [{"id": str(k), "name": f"{k} results"} for k in TOP_K_CHOICES],
        "search_url": f"{PARTIALS}/rag/search",
    }


async def code_urls(sources: list[str]) -> list[str | None]:
    """Where each source opens in Overseer > Code, if it is the app's own:
    each is checked on disk (``file_url``), so off the loop, all at once."""
    return await asyncio.to_thread(lambda: [file_url(s) for s in sources])


async def result_rows(results: list[Any]) -> list[dict[str, Any]]:
    paths = [(r.metadata or {}).get("source") or "" for r in results]
    urls = await code_urls(paths)
    return [
        {
            "rank": r.rank,
            "score": f"{r.score:.2f}",
            "matched": ", ".join(r.matched),
            "source": {"path": path, "url": url} if path else None,
            "content": r.content,
            "open": True,
        }
        for r, path, url in zip(results, paths, urls, strict=True)
    ]
