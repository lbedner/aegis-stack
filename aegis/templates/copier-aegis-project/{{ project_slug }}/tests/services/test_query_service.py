"""``InsightQueryService``: a project's metrics and events, by key and date."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.constants import MetricKeys, Periods, SourceKeys
from app.services.insights.domains.metrics import (
    DAILY_KEYS,
    EVENT_KEYS,
    SNAPSHOT_KEYS,
    InsightQueryService,
)
from app.services.insights.models import (
    InsightEvent,
    InsightMetric,
    InsightMetricType,
    InsightSource,
)
from tests.services._collector_fixtures import seed_project_for_collector


def april(day: int) -> datetime:
    return datetime(2026, 4, day)


# A metric's or an event's type, its day in April,
# and a metric's period or an event's description.
Row = tuple[str, int, str]

METRICS: list[Row] = [
    (MetricKeys.CLONES, 5, Periods.DAILY),
    (MetricKeys.CLONES, 1, Periods.DAILY),
    (MetricKeys.CLONES, 3, Periods.DAILY),
    (MetricKeys.CLONES, 4, Periods.EVENT),
    (MetricKeys.CLONES, 2, Periods.EVENT),
    ("releases", 1, Periods.EVENT),
    ("downloads_total", 1, Periods.CUMULATIVE),
    ("downloads_total", 6, Periods.CUMULATIVE),
]
EVENTS: list[Row] = [
    ("star", 5, "Star #100"),
    ("release", 1, "v0.6.8"),
    ("release", 4, "v0.6.9"),
    ("milestone_github", 2, "New ATH: 100 clones"),
    ("milestone_pypi", 2, "New ATH: 50 downloads"),
    ("feature", 3, "Added Mandarin CLI"),
]


@pytest.fixture
async def insights(async_db_session: AsyncSession) -> InsightQueryService:
    """Reads one project's ``METRICS`` and ``EVENTS``. Where insights belong
    to projects, another has the same: none of its rows are this one's. A
    metric's value is its day."""
    db = async_db_session
    source = InsightSource(
        key=SourceKeys.GITHUB_TRAFFIC,
        display_name="Traffic",
        collection_interval_hours=6,
        enabled=True,
    )
    db.add(source)
    await db.flush()
    types = {
        key: InsightMetricType(
            source_id=source.id, key=key, display_name=key, unit="count"
        )
        for key, _, _ in METRICS
    }
    db.add_all(types.values())
    await db.flush()
    projects = [await seed_project_for_collector(db, slug=s) for s in ("ours", "other")]
    for project in projects if projects[0] else [None]:
        whose = {"project_id": project.id} if project else {}
        for key, day, period in METRICS:
            db.add(
                InsightMetric(
                    metric_type_id=types[key].id,
                    date=april(day),
                    value=float(day),
                    period=period,
                    **whose,
                )
            )
        for kind, day, description in EVENTS:
            db.add(
                InsightEvent(
                    event_type=kind, date=april(day), description=description, **whose
                )
            )
    await db.flush()
    return InsightQueryService(
        session=db, project_id=projects[0].id if projects[0] else None
    )


Read = Callable[[InsightQueryService], Awaitable[Any]]


@pytest.mark.parametrize(
    ("read", "days"),
    [
        # From a day on, that day included, oldest first.
        (lambda s: s.get_daily(MetricKeys.CLONES, april(3)), [3, 5]),
        (lambda s: s.get_daily(MetricKeys.CLONES, april(1)), [1, 3, 5]),
        # Newest first, unlike the days.
        (lambda s: s.get_events(MetricKeys.CLONES, april(3)), [4]),
        (lambda s: s.get_events(MetricKeys.CLONES, april(1)), [4, 2]),
        (lambda s: s.get_all_events(MetricKeys.CLONES), [2, 4]),
        (lambda s: s.get_all_metrics(MetricKeys.CLONES), [5, 4, 3, 2, 1]),
        (lambda s: s.get_release_metrics(), [1]),
    ],
)
async def test_a_metrics_rows_are_read_in_order(
    insights: InsightQueryService, read: Read, days: list[int]
) -> None:
    assert [row.date for row in await read(insights)] == [april(day) for day in days]


@pytest.mark.parametrize(
    ("start", "end", "daily", "events"),
    [(1, 5, {1, 3}, {2, 4}), (2, 4, {3}, {2}), (10, 20, set(), set())],
)
async def test_a_range_has_its_first_day_and_not_its_last(
    insights: InsightQueryService,
    start: int,
    end: int,
    daily: set[int],
    events: set[int],
) -> None:
    asked = (MetricKeys.CLONES, april(start), april(end))

    assert {r.date.day for r in await insights.get_daily_range(*asked)} == daily
    assert {r.date.day for r in await insights.get_events_in_range(*asked)} == events


async def test_values_are_summed_over_the_same_days(
    insights: InsightQueryService,
) -> None:
    clones = MetricKeys.CLONES

    assert await insights.sum_range(clones, april(1), april(5)) == 1 + 3
    assert await insights.sum_daily(clones, april(3)) == 3 + 5


async def test_the_latest_is_the_newest_of_any_period(
    insights: InsightQueryService,
) -> None:
    latest = await insights.get_latest("downloads_total")

    assert latest is not None
    assert (latest.date, latest.value) == (april(6), 6.0)


async def test_a_key_there_is_none_of_has_nothing(
    insights: InsightQueryService,
) -> None:
    """Asked for once: the answer is kept, that there is none too."""
    assert await insights.get_daily("none", april(1)) == []
    assert await insights.get_daily_range("none", april(1), april(9)) == []
    assert await insights.get_latest("none") is None
    assert await insights.sum_range("none", april(1), april(9)) == 0
    assert insights._type_cache == {"none": None}


@pytest.mark.parametrize(
    ("read", "told"),
    [
        (
            lambda s: s.get_insight_events(),
            {description for _, _, description in EVENTS},
        ),
        (
            lambda s: s.get_insight_events(type_filter={"release", "star"}),
            {"v0.6.8", "v0.6.9", "Star #100"},
        ),
        (
            lambda s: s.get_insight_events(cutoff=april(4)),
            {"v0.6.9", "Star #100"},
        ),
        (
            lambda s: s.get_insight_events(cutoff=april(4), type_filter={"release"}),
            {"v0.6.9"},
        ),
        (lambda s: s.get_recent_insight_events(limit=2), {"v0.6.9", "Star #100"}),
        (
            lambda s: s.get_milestone_events(),
            {"New ATH: 100 clones", "New ATH: 50 downloads", "Added Mandarin CLI"},
        ),
    ],
)
async def test_events_are_found_by_type_and_day(
    insights: InsightQueryService, read: Read, told: set[str]
) -> None:
    events = await read(insights)

    assert len(events) == len(told)
    assert {event.description for event in events} == told


async def test_everything_is_loaded_at_once(insights: InsightQueryService) -> None:
    """A key with no rows is there, with none."""
    bulk = await insights.load_all()

    def days(rows: list[InsightMetric]) -> list[int]:
        return [row.date.day for row in rows]

    assert {key: days(rows) for key, rows in bulk.daily.items()} == {
        **{key: [] for key in DAILY_KEYS},
        "clones": [1, 3, 5],
    }
    assert {key: days(rows) for key, rows in bulk.events.items()} == {
        **{key: [] for key in EVENT_KEYS},
        "releases": [1],
    }
    assert {key: row and row.value for key, row in bulk.latest.items()} == {
        **dict.fromkeys(SNAPSHOT_KEYS),
        "downloads_total": 6.0,
    }
    assert [event.date.day for event in bulk.insight_events] == [1, 2, 2, 3, 4, 5]
    assert [source.key for source in bulk.sources] == [SourceKeys.GITHUB_TRAFFIC]


async def test_every_source_is_listed(async_db_session: AsyncSession) -> None:
    keys = {SourceKeys.GITHUB_TRAFFIC, SourceKeys.PYPI}
    for key in keys:
        async_db_session.add(
            InsightSource(
                key=key, display_name=key, collection_interval_hours=6, enabled=True
            )
        )
    await async_db_session.flush()

    sources = await InsightQueryService(async_db_session).get_sources()

    assert {source.key for source in sources} == keys


def test_a_window_is_held_against_the_one_before_it() -> None:
    today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    assert InsightQueryService.compute_cutoffs(14) == (
        today - timedelta(days=14),
        today - timedelta(days=28),
    )
    assert InsightQueryService.compute_cutoffs(9999) == (datetime(2000, 1, 1),) * 2
