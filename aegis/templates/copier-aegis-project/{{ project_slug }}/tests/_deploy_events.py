"""The deploy tables emptied after a test (the suite's database outlives
one)."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete

from app.components.deploy.models import DeployEvent, Deployment
from app.core.db import get_async_session


async def _empty(table: type[DeployEvent] | type[Deployment]) -> None:
    async with get_async_session() as db:
        await db.exec(delete(table))
        await db.commit()


@pytest.fixture
async def no_deploy_events() -> AsyncIterator[None]:
    yield
    await _empty(DeployEvent)


@pytest.fixture
async def no_deploys() -> AsyncIterator[None]:
    yield
    await _empty(Deployment)
