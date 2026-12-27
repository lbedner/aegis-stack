"""
Tests for insights API endpoints.
"""

from datetime import datetime

from fastapi.testclient import TestClient
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core import cache
from app.services.insights.constants import MetricKeys, Periods, SourceKeys
from app.services.insights.models import InsightEvent, InsightMetric
from tests.services._collector_fixtures import seed_project_for_collector
from tests.services.test_collector_service import seed_source

ALL = "/api/v1/insights/all"


@pytest.fixture(autouse=True)
async def _clear_cache() -> None:
    await cache.cache.clear()


async def test_all_is_what_was_collected(
    async_client_with_db: TestClient,
    async_db_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    types = await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)
    project = await seed_project_for_collector(async_db_session)
    its = {"project_id": project.id} if project else {}
    day = datetime(2026, 4, 10)
    metric = InsightMetric(
        date=day,
        metric_type_id=types[MetricKeys.CLONES],
        value=42.0,
        period=Periods.DAILY,
        **its,
    )
    event = InsightEvent(date=day, event_type="release", description="v0.6.9", **its)
    async_db_session.add_all([metric, event])
    await async_db_session.flush()

    response = async_client_with_db.get(ALL, headers=auth_headers)

    assert response.status_code == 200
    data = response.json()
    assert {"daily", "events", "insight_events", "sources", "latest"} <= data.keys()
    [clones] = data["daily"]["clones"]
    assert (clones["value"], clones["period"]) == (42.0, "daily")
    assert clones["date"].startswith("2026-04-10")
    [release] = data["insight_events"]
    assert (release["event_type"], release["description"]) == ("release", "v0.6.9")


def test_all_of_nothing_is_empty(
    async_client_with_db: TestClient, auth_headers: dict[str, str]
) -> None:
    response = async_client_with_db.get(ALL, headers=auth_headers)

    assert response.status_code == 200
    assert (response.json()["insight_events"], response.json()["sources"]) == ([], [])
