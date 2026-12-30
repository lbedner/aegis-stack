"""The tracker over HTTP: its sources, syncing one now, and the milestones
and items they hold. The tracker is the app's, so reading is an admin's
(``get_admin_reader``) and a change an operator's (``get_admin_actor``)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.services.shared.deps import Actor, get_admin_actor, get_admin_reader
from app.services.tracker.deps import get_tracker_service
from app.services.tracker.service import (
    ITEMS,
    MOST_ITEMS,
    SourceConfiguredError,
    SourceNameError,
    SourceNotFoundError,
    SourceRow,
    State,
    SyncFailedError,
    SyncUnderWayError,
    TrackerCounts,
    TrackerItem,
    TrackerMilestone,
    TrackerService,
    TrackerSource,
)

router = APIRouter(prefix="/tracker", tags=["tracker"])
Tracker = Annotated[TrackerService, Depends(get_tracker_service)]
READ = [Depends(get_admin_reader)]
CHANGE = [Depends(get_admin_actor)]


class SourceAdd(BaseModel):
    location: str
    provider: str = "github"


@router.get("/counts", response_model=TrackerCounts, dependencies=READ)
async def read_counts(svc: Tracker) -> TrackerCounts:
    """What the tracker holds, pull requests left out."""
    return await svc.counts()


@router.get("/sources", response_model=list[SourceRow], dependencies=READ)
async def list_sources(svc: Tracker) -> list[TrackerSource]:
    """Each source, when it last synced and why it last failed."""
    return await svc.sources()


@router.post("/sources", response_model=SourceRow, status_code=status.HTTP_201_CREATED)
async def add_source(
    body: SourceAdd, svc: Tracker, actor: Annotated[Actor, Depends(get_admin_actor)]
) -> TrackerSource:
    """Keep a repo in sync, read with the caller's connected GitHub account
    where they have one."""
    try:
        return await svc.add_source(body.provider, body.location, actor.id)
    except SourceNameError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e


@router.post("/sources/{source_id}/sync", response_model=SourceRow, dependencies=CHANGE)
async def sync_source(source_id: int, svc: Tracker) -> TrackerSource:
    try:
        return await svc.sync(source_id)
    except SourceNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SyncUnderWayError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except SyncFailedError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.delete(
    "/sources/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=CHANGE,
)
async def remove_source(source_id: int, svc: Tracker) -> None:
    """Stop keeping a source, and drop what it held here."""
    try:
        await svc.remove_source(source_id)
    except SourceNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except SourceConfiguredError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e


@router.get("/milestones", response_model=list[TrackerMilestone], dependencies=READ)
async def list_milestones(
    svc: Tracker, source_id: int | None = None, state: State | None = None
) -> list[TrackerMilestone]:
    """Milestones, the soonest due first."""
    return await svc.milestones(source_id, state)


@router.get("/items", response_model=list[TrackerItem], dependencies=READ)
async def list_items(
    svc: Tracker,
    source_id: int | None = None,
    state: State | None = None,
    milestone: str | None = None,
    number: int | None = None,
    label: str | None = None,
    assignee: str | None = None,
    text: str | None = None,
    pull_requests: bool = False,
    limit: int = Query(ITEMS, ge=1, le=MOST_ITEMS),
    offset: int = Query(0, ge=0),
) -> list[TrackerItem]:
    """Items, the last changed first; ``milestone`` is one's key, and
    ``number`` an item's own."""
    return await svc.items(
        source_id=source_id,
        state=state,
        milestone=milestone,
        number=number,
        label=label,
        assignee=assignee,
        text=text,
        pull_requests=pull_requests,
        limit=limit,
        offset=offset,
    )
