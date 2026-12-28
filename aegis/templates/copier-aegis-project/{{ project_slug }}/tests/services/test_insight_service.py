"""
Tests for InsightService query layer and record detection.
"""

from datetime import date, datetime, time, timedelta
from typing import Any

import pytest
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights import aggregates
from app.services.insights.constants import MetricKeys, Periods, SourceKeys
from app.services.insights.models import EventOrigin, InsightEvent, InsightMetric
from app.services.insights.service import InsightService
from app.services.insights.utils import today as midnight
from tests._session import in_turn

from ._collector_fixtures import seed_project_for_collector
from .test_collector_service import seed_source


async def _project_id(db: AsyncSession) -> dict[str, int]:
    """The one project of the test, for what must have one; none in a stack
    without sign-in, which has no projects."""
    try:
        from app.services.insights.models import Project
    except ImportError:
        return {}
    project = (await db.exec(select(Project).limit(1))).first()
    project = project or await seed_project_for_collector(db)
    return {"project_id": project.id}


async def _seed_metrics(
    db: AsyncSession,
    metric_type_id: int,
    values: dict[datetime, float],
    period: str = Periods.DAILY,
) -> None:
    its = await _project_id(db)
    db.add_all(
        InsightMetric(
            date=date, metric_type_id=metric_type_id, value=value, period=period, **its
        )
        for date, value in values.items()
    )
    await db.flush()


@pytest.fixture
async def clones(async_db_session: AsyncSession) -> int:
    """The id of GitHub's clones, its source seeded."""
    types = await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)
    return types[MetricKeys.CLONES]


@pytest.mark.parametrize(
    ("then", "broken", "record"),
    [
        (None, True, (100.0, None, None)),
        (200.0, True, (200.0, 100.0, datetime(2026, 3, 20))),
        (100.0, False, (100.0, None, None)),
        (50.0, False, (100.0, None, None)),
    ],
)
async def test_a_record_is_broken_by_more_and_keeps_the_last(
    async_db_session: AsyncSession,
    clones: int,
    then: float | None,
    broken: bool,
    record: tuple[float, float | None, datetime | None],
) -> None:
    """The first value of a metric is its first record."""
    service = InsightService(async_db_session)
    told = await service.check_and_update_records(clones, 100.0, datetime(2026, 3, 20))
    if then is not None:
        told = await service.check_and_update_records(
            clones, then, datetime(2026, 3, 21)
        )

    assert told is broken
    [kept] = await service.get_records()
    assert (kept.value, kept.previous_value, kept.previous_date) == record


@pytest.mark.parametrize(
    ("days", "total"), [({}, 0.0), ({0: 10.0, 6: 20.0, 13: 40.0, 20: 999.0}, 70.0)]
)
async def test_the_rolling_total_is_of_the_last_14_days(
    async_db_session: AsyncSession, clones: int, days: dict[int, float], total: float
) -> None:
    values = {midnight() - timedelta(days=ago): value for ago, value in days.items()}
    await _seed_metrics(async_db_session, clones, values)

    assert await InsightService(async_db_session).get_rolling_14d(clones) == total


async def test_an_event_added_is_among_the_events(
    async_db_session: AsyncSession,
) -> None:
    service = InsightService(async_db_session, **await _project_id(async_db_session))

    added = [
        await service.add_event("release", "Shipped", metadata={"version": "0.6.8"}),
        await service.add_event("reddit_post", "NWN post"),
    ]

    def told(events: list[InsightEvent]) -> list[tuple[str, str, object]]:
        return sorted((e.event_type, e.description, str(e.metadata_)) for e in events)

    assert told(await service.get_events()) == told(added)
    assert added[0].metadata_ == {"version": "0.6.8"}
    assert added[0].origin == EventOrigin.USER


@pytest.mark.parametrize(
    ("source", "key", "ask"),
    [
        (SourceKeys.GITHUB_STARS, MetricKeys.NEW_STAR, InsightService.get_stars),
        (SourceKeys.GITHUB_TRAFFIC, MetricKeys.REFERRERS, InsightService.get_referrers),
        (SourceKeys.REDDIT, MetricKeys.POST_STATS, InsightService.get_reddit_posts),
    ],
)
async def test_the_newest_come_first_and_none_before_the_app_is_seeded(
    async_db_session: AsyncSession, source: str, key: str, ask: Any
) -> None:
    service = InsightService(async_db_session)
    before = await ask(service)
    types = await seed_source(async_db_session, source)
    days = {datetime(2026, 3, day): float(day) for day in (1, 3, 2)}
    await _seed_metrics(async_db_session, types[key], days, Periods.EVENT)

    assert before == []
    assert [row.value for row in await ask(service)] == [3, 2, 1]


@in_turn
async def test_a_range_has_both_its_days_whole(
    async_db_session: AsyncSession, clones: int
) -> None:
    days = [date(2026, 3, day) for day in (1, 2, 3, 4)]
    late = {datetime.combine(day, time(23, 59)): float(day.day) for day in days}
    await _seed_metrics(async_db_session, clones, late)
    service = InsightService(async_db_session, **await _project_id(async_db_session))
    for day in days:
        await service.add_event("feature", str(day.day), event_date=day)

    metrics = await service.get_metrics(from_date=days[1], to_date=days[2])
    events = await service.get_events(from_date=days[1], to_date=days[2])

    assert sorted(row.value for row in metrics) == [2, 3]
    assert [event.description for event in events] == ["3", "2"]
    assert len(await service.get_metrics(metric_keys=[MetricKeys.CLONES])) == 4
    assert await service.get_metrics(source_key=SourceKeys.PYPI) == []


async def test_metric_types_are_a_sources_own(async_db_session: AsyncSession) -> None:
    stars = await seed_source(async_db_session, SourceKeys.GITHUB_STARS)
    await seed_source(async_db_session, SourceKeys.PYPI)
    service = InsightService(async_db_session)

    sources = {source.key: source.id for source in await service.get_sources()}
    types = await service.get_metric_types(sources[SourceKeys.GITHUB_STARS])

    assert sources.keys() == {SourceKeys.GITHUB_STARS, SourceKeys.PYPI}
    assert {kind.key: kind.id for kind in types} == stars


async def test_the_summary_is_of_what_there_is(
    async_db_session: AsyncSession, clones: int
) -> None:
    await _seed_metrics(async_db_session, clones, {datetime(2026, 3, 31): 345.0})
    service = InsightService(async_db_session)
    await service.check_and_update_records(clones, 345.0, datetime(2026, 3, 31))

    summary = await service.get_status_summary()

    assert summary["total_metrics"] == 1
    [source] = summary["sources"]
    assert source["key"] == SourceKeys.GITHUB_TRAFFIC
    assert source["last_collected"] is not None
    assert [record["value"] for record in summary["records"]] == [345.0]


async def test_the_summary_of_nothing_is_empty(async_db_session: AsyncSession) -> None:
    summary = await InsightService(async_db_session).get_status_summary()

    assert summary == {"sources": [], "records": [], "total_metrics": 0}


async def test_the_daily_aggregate_sums_each_sources_daily_metrics(
    async_db_session: AsyncSession,
) -> None:
    """``insights.daily``: each source's daily metrics summed over the
    window; a cumulative or snapshot row is a level, never added up."""
    types = await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)
    clones, views = types[MetricKeys.CLONES], types[MetricKeys.VIEWS]
    today = midnight()
    ago = {n: today - timedelta(days=n) for n in (1, 60)}
    await _seed_metrics(async_db_session, clones, {today: 4, ago[1]: 6, ago[60]: 100})
    await _seed_metrics(async_db_session, views, {today: 9})
    await _seed_metrics(async_db_session, views, {today: 500}, Periods.CUMULATIVE)

    week = await aggregates.daily(async_db_session, 7)
    ever = await aggregates.daily(async_db_session, None)

    assert week.by_source == {SourceKeys.GITHUB_TRAFFIC: {"clones": 10, "views": 9}}
    assert ever.by_source[SourceKeys.GITHUB_TRAFFIC]["clones"] == 110
