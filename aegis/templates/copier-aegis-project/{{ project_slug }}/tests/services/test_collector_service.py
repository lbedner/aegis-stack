"""
Tests for CollectorService orchestration layer.

The first helpers are what the tests of each collector share.
"""

from collections import defaultdict
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.cache import get_cache
from app.services.insights.adapters.collectors import collection
from app.services.insights.adapters.collectors.base import CollectionResult
from app.services.insights.adapters.collectors.collection import CollectorService
from app.services.insights.constants import (
    MetricKeys,
    Periods,
    SourceKeys,
    all_insights_key,
    project_insights_key,
)
from app.services.insights.models import (
    InsightEvent,
    InsightMetric,
    InsightMetricType,
    InsightSource,
)
from app.services.insights.seed import DEFAULT_METRIC_TYPES, DEFAULT_SOURCES
from tests._cli import invoke
from tests._session import in_turn, rows_of

from ._collector_fixtures import collector_kwargs, seed_project_for_collector


async def seed_source(
    db: AsyncSession, key: str, *types: str, enabled: bool = True
) -> dict[str, int]:
    """One source and its metric types (or only ``types``), as the app seeds
    them; the types' ids."""
    [given] = [source for source in DEFAULT_SOURCES if source["key"] == key]
    source = InsightSource(**(given | {"enabled": enabled}))
    db.add(source)
    await db.flush()
    kinds = [
        InsightMetricType(source_id=source.id, **kind)
        for kind in DEFAULT_METRIC_TYPES[key]
        if not types or kind["key"] in types
    ]
    db.add_all(kinds)
    await db.flush()
    return {kind.key: kind.id or 0 for kind in kinds}


async def written(db: AsyncSession) -> dict[str, list[InsightMetric]]:
    """The metric rows there are, by their type's key."""
    keys = {kind.id: kind.key for kind in await rows_of(db, InsightMetricType)}
    rows = defaultdict(list)
    for row in await rows_of(db, InsightMetric):
        rows[keys[row.metric_type_id]].append(row)
    return dict(rows)


@pytest.fixture
def fetched(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> list[bool]:
    """Every source has a collector that writes one row. For each time one
    ran: whether a transaction was open."""
    runs: list[bool] = []

    class Collector:
        def __init__(self, db: AsyncSession, project: object | None = None) -> None:
            pass

        async def collect(self) -> CollectionResult:
            runs.append(async_db_session.in_transaction())
            return CollectionResult(source_key="mock", success=True, rows_written=1)

    registry = dict.fromkeys(SourceKeys.ALL, Collector)
    monkeypatch.setattr(collection, "COLLECTOR_REGISTRY", registry)
    return runs


class TestCollectSource:
    @pytest.mark.parametrize(
        ("key", "seeded", "told"),
        [
            ("nonexistent_source", False, "No collector registered"),
            (SourceKeys.GITHUB_TRAFFIC, False, "not found in database"),
            (SourceKeys.GITHUB_TRAFFIC, True, "disabled"),
        ],
    )
    async def test_a_source_that_cannot_be_collected_is_not(
        self,
        async_db_session: AsyncSession,
        fetched: list[bool],
        key: str,
        seeded: bool,
        told: str,
    ) -> None:
        if seeded:
            await seed_source(async_db_session, key, enabled=False)

        result = await CollectorService(async_db_session).collect_source(key)

        assert result.success is False and told in (result.error or "")
        assert fetched == []

    async def test_it_is_fetched_with_no_transaction_open(
        self, async_db_session: AsyncSession, fetched: list[bool]
    ) -> None:
        """Collectors fetch over the network (and read keys, on a connection
        of their own): on SQLite an open transaction holds the one write lock
        through all of it, and the key read waits behind its own caller."""
        await seed_source(
            async_db_session, SourceKeys.GITHUB_TRAFFIC, MetricKeys.CLONES
        )

        result = await CollectorService(async_db_session).collect_source(
            SourceKeys.GITHUB_TRAFFIC
        )

        assert result.success is True
        assert fetched == [False]
        [source] = await rows_of(async_db_session, InsightSource)
        assert source.last_collected_at is not None

    @pytest.mark.parametrize("skipped", [False, True])
    async def test_what_it_collects_empties_the_cached_payload(
        self,
        async_db_session: AsyncSession,
        fetched: list[bool],
        monkeypatch: pytest.MonkeyPatch,
        skipped: bool,
    ) -> None:
        """The pages show it at once, not when the payload expires. A source
        with nothing configured collects nothing, and clears nothing. A
        project's own payload goes with it."""
        key = SourceKeys.GITHUB_TRAFFIC
        project = await seed_project_for_collector(async_db_session)
        await seed_source(async_db_session, key, MetricKeys.CLONES)
        if skipped:
            nothing = CollectionResult(source_key=key, success=True, skipped=True)
            collector = collection.COLLECTOR_REGISTRY[key]
            monkeypatch.setattr(collector, "collect", AsyncMock(return_value=nothing))
        cache = get_cache()
        shown = [
            all_insights_key(),
            *([project_insights_key(project.id)] if project else []),
        ]
        for payload in shown:
            await cache.set(payload, {"old": True})

        service = CollectorService(async_db_session, **collector_kwargs(project))
        await service.collect_source(key)

        for payload in shown:
            assert await cache.get(payload) == ({"old": True} if skipped else None)
            await cache.invalidate(payload)


class TestCollectAll:
    @in_turn
    async def test_only_the_enabled_sources_are_collected(
        self, async_db_session: AsyncSession, fetched: list[bool]
    ) -> None:
        for key, kind in (
            (SourceKeys.GITHUB_TRAFFIC, MetricKeys.CLONES),
            (SourceKeys.PYPI, MetricKeys.DOWNLOADS_TOTAL),
            (SourceKeys.REDDIT, MetricKeys.POST_STATS),
        ):
            enabled = key != SourceKeys.REDDIT
            await seed_source(async_db_session, key, kind, enabled=enabled)

        results = await CollectorService(async_db_session).collect_all()

        assert results.keys() == {SourceKeys.GITHUB_TRAFFIC, SourceKeys.PYPI}

    async def test_no_sources_are_no_results(
        self, async_db_session: AsyncSession
    ) -> None:
        assert await CollectorService(async_db_session).collect_all() == {}


class TestCheckRecords:
    @pytest.mark.parametrize(
        ("clones", "broken"),
        [(999.0, []), (1500.0, ["GitHub 1-Day Clones: 1,500 (was 1,000)"])],
    )
    async def test_a_record_is_what_beats_the_last(
        self, async_db_session: AsyncSession, clones: float, broken: list[str]
    ) -> None:
        """And is kept as a milestone, which the next is held to."""
        # The records checked are GitHub's: none in a stack without it.
        pytest.importorskip("app.services.insights.adapters.collectors.github_traffic")
        types = await seed_source(
            async_db_session, SourceKeys.GITHUB_TRAFFIC, MetricKeys.CLONES
        )
        project = await seed_project_for_collector(async_db_session)
        its: dict[str, Any] = {"project_id": project.id} if project else {}
        milestone = InsightEvent(
            date=datetime(2026, 4, 1),
            event_type="milestone_github",
            description="1,000 (GitHub 1-Day Clones)",
            metadata_={"category": "daily_clones"},
            **its,
        )
        metric = InsightMetric(
            date=datetime(2026, 4, 10),
            metric_type_id=types[MetricKeys.CLONES],
            value=clones,
            period=Periods.DAILY,
            **its,
        )
        async_db_session.add_all([milestone, metric])
        await async_db_session.flush()

        service = CollectorService(async_db_session, **collector_kwargs(project))

        assert await service._check_records(SourceKeys.GITHUB_TRAFFIC) == broken
        milestones = await rows_of(async_db_session, InsightEvent)
        assert len(milestones) == 1 + len(broken)

    @in_turn
    async def test_a_14_day_record_is_not_its_own_14(
        self, async_db_session: AsyncSession
    ) -> None:
        """The label's 14 was read as the record: 12 after 10 went unsaid."""
        pytest.importorskip("app.services.insights.adapters.collectors.github_traffic")
        types = await seed_source(
            async_db_session, SourceKeys.GITHUB_TRAFFIC, MetricKeys.CLONES_14D
        )
        project = await seed_project_for_collector(async_db_session)
        its: dict[str, Any] = {"project_id": project.id} if project else {}
        service = CollectorService(async_db_session, **collector_kwargs(project))

        broken = []
        for day, value in ((10, 10.0), (11, 12.0), (12, 11.0)):
            metric = InsightMetric(
                date=datetime(2026, 4, day),
                metric_type_id=types[MetricKeys.CLONES_14D],
                value=value,
                period=Periods.DAILY,
                **its,
            )
            async_db_session.add(metric)
            await async_db_session.flush()
            broken += await service._check_records(SourceKeys.GITHUB_TRAFFIC)

        assert broken == [
            "GitHub 14-Day Clones: 10 (was 0)",
            "GitHub 14-Day Clones: 12 (was 10)",
        ]

    async def test_a_source_without_records_breaks_none(
        self, async_db_session: AsyncSession
    ) -> None:
        service = CollectorService(async_db_session)
        assert await service._check_records(SourceKeys.REDDIT) == []


def test_a_sources_interval_follows_the_schedule() -> None:
    """A stack seeded when traffic was expected every 6 hours showed it
    stale each day: seeding again, at start, corrects the row."""
    from sqlalchemy import create_engine
    from sqlmodel import Session, SQLModel, select

    from app.services.insights.seed import seed_insight_tables

    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            InsightSource(
                key=SourceKeys.GITHUB_TRAFFIC,
                display_name="GitHub Traffic",
                collection_interval_hours=6,
                enabled=False,
            )
        )
        session.commit()
        seed_insight_tables(session)
        traffic = session.exec(
            select(InsightSource).where(InsightSource.key == SourceKeys.GITHUB_TRAFFIC)
        ).one()
        assert traffic.collection_interval_hours == 24
        assert traffic.enabled is False


@pytest.mark.parametrize(
    ("result", "said"),
    [
        ({"rows_written": 3, "rows_skipped": 2}, ["3", "2"]),
        ({"rows_written": 3, "error": "put off"}, ["3", "put off"]),
        ({"records_broken": ["Clones: 9", "Views: 8"]}, ["Clones: 9, Views: 8"]),
        ({"skipped": True, "error": "no token"}, ["SKIPPED", "no token"]),
        ({"success": False, "error": "HTTP 500"}, ["FAILED", "HTTP 500"]),
    ],
    ids=["done", "put-off", "record", "not-set-up", "failed"],
)
def test_collecting_from_a_shell_says_how_it_went(
    monkeypatch: pytest.MonkeyPatch, result: dict[str, Any], said: list[str]
) -> None:
    told = CollectionResult(**{"source_key": "pypi", "success": True} | result)
    ask = AsyncMock(return_value=told)
    monkeypatch.setattr(CollectorService, "collect_source", ask)

    output = invoke(["insights", "collect", "pypi", "--lookback-days", "30"]).output

    assert [part for part in ["pypi", *said] if part not in output] == []
    failed = {word for word in ("SKIPPED", "FAILED") if word in output}
    assert failed == {"SKIPPED", "FAILED"} & set(said)
    ask.assert_awaited_once_with("pypi", lookback_days=30)
