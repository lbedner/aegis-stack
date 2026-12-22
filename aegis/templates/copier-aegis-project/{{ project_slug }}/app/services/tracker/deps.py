"""FastAPI dependency provider for the tracker service."""

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.db import get_async_db
from app.services.tracker.service import TrackerService


def get_tracker_service(db: AsyncSession = Depends(get_async_db)) -> TrackerService:
    """The tracker is the app's: each route guards itself as an admin's."""
    return TrackerService(db)
