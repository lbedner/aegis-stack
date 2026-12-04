"""Fragments for Overseer > AI's knowledge: a collection's files and a
folder of them, a new collection, a source added or removed, all
re-indexed, deleting it, its indexing job, and a search. Mounted under
``overseer_ai``'s router where the stack has RAG (``HAS_RAG``)."""

from pathlib import PurePosixPath
from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, Response, StreamingResponse

from app.components.web_frontend import overseer_ai_rag
from app.components.web_frontend.overseer_ai_common import PARTIALS
from app.components.web_frontend.overseer_live import event_stream, heartbeat
from app.components.web_frontend.rendering import (
    dialog,
    go_to,
    toast_response,
    with_query,
)
from app.core.cache import CacheService, get_cache
from app.core.log import logger

router = APIRouter()


@router.get("/collections/{name}/drawer", response_class=HTMLResponse)
async def collection_drawer(
    request: Request, name: str, cache: CacheService = Depends(get_cache)
) -> Response:
    context = await overseer_ai_rag.collection_context(cache, name)
    if context is None:
        raise HTTPException(status_code=404, detail="No such collection.")
    return dialog(request, "pages/overseer/ai/_collection_drawer.html", **context)


@router.get("/collections/{name}/folder", response_class=HTMLResponse)
async def collection_folder(
    request: Request, name: str, path: str, cache: CacheService = Depends(get_cache)
) -> Response:
    context = await overseer_ai_rag.folder_context(cache, name, path)
    if context is None:
        raise HTTPException(status_code=404, detail="No such folder.")
    return dialog(request, "pages/overseer/ai/_collection_folder.html", **context)


@router.get("/collections/{name}/confirm-delete", response_class=HTMLResponse)
async def confirm_delete_collection(request: Request, name: str) -> Response:
    return dialog(
        request,
        "pages/overseer/_confirm.html",
        title=f"Delete {name}?",
        body="Every chunk in it goes; agents stop finding it. The source files stay.",
        url=f"{PARTIALS}/collections/{name}",
        label="Delete",
        method="delete",
        done="Collection deleted",
    )


@router.delete("/collections/{name}", status_code=204)
async def delete_collection(name: str) -> Response:
    try:
        overseer_ai_rag.idle(name)
    except ValueError as exc:  # being indexed: its next batch would remake it
        raise HTTPException(status_code=409, detail=str(exc)) from None
    if not await overseer_ai_rag.delete_collection(name):
        raise HTTPException(status_code=404, detail="No such collection.")
    return Response(status_code=204)


@router.get("/collections/new", response_class=HTMLResponse)
async def new_collection(request: Request) -> Response:
    return await _sources_dialog(request, None)


@router.get("/collections/{name}/add", response_class=HTMLResponse)
async def add_to_collection(request: Request, name: str) -> Response:
    return await _sources_dialog(request, name)


async def _sources_dialog(request: Request, name: str | None) -> Response:
    """The steps to fill a collection: a new one (``name`` None) or ``name``."""
    return dialog(
        request,
        "pages/overseer/ai/_sources_dialog.html",
        **await overseer_ai_rag.sources_context(name),
    )


@router.post("/sources")
async def add_sources(request: Request) -> Response:
    """Files uploaded and parts of the app picked (their code, by the twin)
    into a collection, made if new, indexed as a background job: the dialog
    closes at once and the collection opens, its drawer following the job.
    Read by hand: a picker left empty sends its field as a string, which a
    typed ``list[UploadFile]`` refuses."""
    form = await request.form()
    uploads = [
        (f.filename or "", await f.read())
        for f in form.getlist("file")
        if not isinstance(f, str)
    ]
    picked = [p for p in form.getlist("part") if isinstance(p, str)]
    extensions = [e for e in form.getlist("extension") if isinstance(e, str)]
    name = str(form.get("collection") or "").strip()
    try:
        await overseer_ai_rag.start_adding(name, uploads, picked, extensions)
    except ValueError as exc:  # LoaderError, nothing readable, is one too
        return toast_response(str(exc), "error")
    except Exception as exc:  # the index failing: said, and logged in full
        logger.exception("overseer.ai.sources.failed", collection=name)
        return toast_response(f"Could not add sources: {exc}", "error")
    return go_to(
        overseer_ai_rag.collection_url(name),
        f"Indexing {name}...",
        target="#overseer-main",
    )


@router.get("/collections/{name}/sources/remove", response_class=HTMLResponse)
async def confirm_remove_source(request: Request, name: str, source: str) -> Response:
    return dialog(
        request,
        "pages/overseer/_confirm.html",
        title="Remove this source?",
        body=f"{source} leaves {name}; agents stop finding it. An uploaded copy "
        "goes with it, a file the server holds stays.",
        url=with_query(f"{PARTIALS}/collections/{name}/sources", source=source),
        label="Remove",
        method="delete",
        done="Source removed",
    )


@router.delete("/collections/{name}/sources", status_code=204)
async def remove_source(name: str, source: str) -> Response:
    if not (await overseer_ai_rag.remove_source(name, source)).chunk_count:
        raise HTTPException(status_code=404, detail="No such source.")
    return Response(status_code=204)


@router.post("/collections/{name}/reindex")
async def reindex(name: str, source: str | None = None) -> Response:
    """Every source of ``name`` re-indexed (or ``source`` alone), as a
    background job its drawer follows."""
    try:
        await overseer_ai_rag.start_reindex(name, source)
    except ValueError as exc:  # already being indexed
        return toast_response(str(exc), "error")
    return go_to(
        overseer_ai_rag.collection_url(name),
        f"Re-indexing {PurePosixPath(source).name if source else name}...",
        target="#overseer-main",
    )


@router.get("/collections/{name}/jobs/{job_id}/events")
async def collection_job_events(name: str, job_id: str) -> StreamingResponse:
    """A collection's indexing job, pushed to its drawer as it changes."""
    return event_stream(heartbeat(overseer_ai_rag.job_events(name, job_id)))


@router.post("/rag/search", response_class=HTMLResponse)
async def rag_search(
    request: Request,
    collection: Annotated[str, Form()] = "",
    query: Annotated[str, Form()] = "",
    top_k: Annotated[int, Form()] = 5,
) -> Response:
    """The chunks the index returns for ``query``, ranked; a search it
    refuses (a collection another model embedded) is the error toast."""
    if not query.strip():
        return toast_response("Ask the index something.", "error")
    try:
        results = await overseer_ai_rag.search(
            query=query.strip(), collection_name=collection, top_k=top_k
        )
    except ValueError as exc:
        return toast_response(str(exc), "error")
    return dialog(
        request,
        "pages/overseer/ai/_search_results.html",
        query=query.strip(),
        rows=await overseer_ai_rag.result_rows(results),
    )
