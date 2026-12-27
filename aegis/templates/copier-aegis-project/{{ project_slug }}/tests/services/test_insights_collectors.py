"""
Tests for what every insight collector is built on: BaseCollector's helpers,
the ClickHouse query, and the shapes of what is kept.
"""

from datetime import datetime

import httpx
from pydantic import ValidationError
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import base
from app.services.insights.adapters.collectors.base import CollectionResult
from app.services.insights.adapters.collectors.github_traffic import (
    GitHubTrafficCollector,
)
from app.services.insights.constants import MetricKeys, Periods, SourceKeys
from app.services.insights.schemas import ReferrerEntry, StarProfileMetadata

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written

# --- clickhouse_query: the public endpoint fails now and then with a 5xx the
# next request does not -------------------------------------------------------

ROWS = [["2026-10-01", 3]]


def _answering(statuses: list[int]) -> tuple[httpx.AsyncClient, list[int]]:
    """A client whose requests are answered with ``statuses`` in turn (the
    last one from then on), and the statuses it answered."""
    calls: list[int] = []

    def answer(_request: httpx.Request) -> httpx.Response:
        code = statuses[min(len(calls), len(statuses) - 1)]
        calls.append(code)
        return httpx.Response(code, json={"data": ROWS})

    return httpx.AsyncClient(transport=httpx.MockTransport(answer)), calls


class TestClickhouseQuery:
    @pytest.fixture(autouse=True)
    def _waits(self, monkeypatch: pytest.MonkeyPatch) -> list[float]:
        waited: list[float] = []

        async def instant(seconds: float) -> None:
            waited.append(seconds)

        monkeypatch.setattr(base.asyncio, "sleep", instant)
        return waited

    async def test_a_passing_5xx_is_retried(self, _waits: list[float]) -> None:
        client, calls = _answering([500, 503, 200])

        assert await base.clickhouse_query(client, "SELECT 1") == ROWS
        assert calls == [500, 503, 200]
        assert _waits == [5.0, 10.0]

    async def test_a_lasting_5xx_still_fails(self) -> None:
        client, calls = _answering([500])

        with pytest.raises(httpx.HTTPStatusError):
            await base.clickhouse_query(client, "SELECT 1")
        assert len(calls) == 3

    async def test_a_4xx_is_not_retried(self, _waits: list[float]) -> None:
        """A bad query stays bad; retrying it only delays the error."""
        client, calls = _answering([400, 200])

        with pytest.raises(httpx.HTTPStatusError):
            await base.clickhouse_query(client, "SELECT 1")
        assert (calls, _waits) == ([400], [])


# --- BaseCollector ------------------------------------------------------------


class TestBaseCollector:
    @pytest.fixture
    async def collector(self, async_db_session: AsyncSession) -> GitHubTrafficCollector:
        """A concrete one, its source not seeded yet."""
        project = await seed_project_for_collector(async_db_session)
        return GitHubTrafficCollector(async_db_session, **collector_kwargs(project))

    @pytest.mark.parametrize(
        ("period", "created", "kept"),
        [
            (Periods.DAILY, False, [400.0]),
            # Each is one of its own: a day has many stars.
            (Periods.EVENT, True, [345.0, 400.0]),
        ],
    )
    async def test_a_day_has_one_row_and_as_many_events_as_there_were(
        self,
        async_db_session: AsyncSession,
        collector: GitHubTrafficCollector,
        period: str,
        created: bool,
        kept: list[float],
    ) -> None:
        await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)
        clones = await collector.get_metric_type(MetricKeys.CLONES)

        told = [
            (
                await collector.upsert_metric(
                    clones, datetime(2026, 3, 31), value, period
                )
            )
            for value in (345.0, 400.0)
        ]

        assert [new for _, new in told] == [True, created]
        assert told[-1][0].value == 400.0
        rows = (await written(async_db_session))[MetricKeys.CLONES]
        assert [row.value for row in rows] == kept

    async def test_what_is_not_seeded_is_said_so(
        self, async_db_session: AsyncSession, collector: GitHubTrafficCollector
    ) -> None:
        with pytest.raises(RuntimeError, match="InsightSource 'github_traffic' not"):
            await collector.get_source()

        await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)

        assert (await collector.get_source()).key == SourceKeys.GITHUB_TRAFFIC
        with pytest.raises(RuntimeError, match="'nonexistent_metric' not found"):
            await collector.get_metric_type("nonexistent_metric")


# --- shapes -------------------------------------------------------------------


def test_a_result_starts_with_nothing_done() -> None:
    result = CollectionResult(source_key="test", success=True)
    assert (result.rows_written, result.rows_skipped) == (0, 0)
    assert (result.records_broken, result.error, result.skipped) == ([], None, False)


def test_a_count_is_never_negative() -> None:
    with pytest.raises(ValidationError):
        CollectionResult(source_key="test", success=True, rows_written=-1)
    with pytest.raises(ValidationError):
        ReferrerEntry(views=-1, uniques=0)


def test_a_profile_needs_only_its_name() -> None:
    minimal = StarProfileMetadata(username="anonymous")
    assert (minimal.followers, minimal.location) == (0, None)
