"""
Tests for PlausibleCollector: visitors and page engagement from Plausible.
"""

from types import SimpleNamespace

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import base
from app.services.insights.adapters.collectors.plausible import PlausibleCollector
from app.services.insights.constants import MetricKeys, SourceKeys
from tests._fake_dns import web_answers

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written


def _day(date: str, visitors: int) -> dict[str, object]:
    return {
        "date": date,
        "visitors": visitors,
        "pageviews": visitors * 2,
        "visit_duration": 45.5,
        "bounce_rate": 35.0,
    }


def _stats(request: httpx.Request) -> httpx.Response:
    """Plausible: a day with visitors, and one with none."""
    asked = request.url.params
    rows: list[dict[str, object]]
    if request.url.path.endswith("timeseries"):
        rows = [_day("2026-04-10", 0), _day("2026-04-11", 100)]
    elif request.url.path.endswith("query"):
        # In the order asked: visitors, pageviews, bounce rate, time, scroll
        # (which a site may not measure).
        rows = [
            {"dimensions": ["/docs"], "metrics": [60, 150, 35.0, 120.0, 75.0]},
            {"dimensions": ["/"], "metrics": [40, 100, 40.0, 30.0]},
        ]
    elif asked["property"] == "visit:source":
        rows = [{"source": "github.com", "visitors": 30}]
    else:
        rows = [{"country": "Canada", "visitors": 30}]
    return httpx.Response(200, json={"results": rows})


async def _collector(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, key: str | None = "apikey123"
) -> PlausibleCollector:
    site = "docs.example.com"
    env = SimpleNamespace(INSIGHT_PLAUSIBLE_API_KEY=key, INSIGHT_PLAUSIBLE_SITES=site)
    monkeypatch.setattr(base, "settings", env)
    await seed_source(db, SourceKeys.PLAUSIBLE)
    project = await seed_project_for_collector(
        db, plausible_api_key=key, plausible_site=site
    )
    return PlausibleCollector(db, **collector_kwargs(project))


async def test_what_it_reads_is_kept_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = web_answers(monkeypatch, _stats)
    stats = await _collector(async_db_session, monkeypatch)

    first, second = [await stats.collect() for _ in range(2)]

    assert first.success and first.source_key == SourceKeys.PLAUSIBLE
    assert (first.rows_written, first.rows_skipped) == (11, 0)
    assert (second.success, second.rows_written, second.rows_skipped) == (True, 0, 11)
    assert {r.headers["Authorization"] for r in asked} == {"Bearer apikey123"}
    rows = await written(async_db_session)
    assert {key: [row.value for row in its] for key, its in rows.items()} == {
        # A day with no visitors is kept too: not the same as not collected.
        MetricKeys.VISITORS: [0, 100],
        MetricKeys.PAGEVIEWS: [0, 200],
        MetricKeys.AVG_DURATION: [45.5, 45.5],
        MetricKeys.BOUNCE_RATE: [35, 35],
        MetricKeys.TOP_PAGES: [2],
        MetricKeys.TOP_COUNTRIES: [1],
        MetricKeys.TOP_SOURCES: [1],
    }
    pages = rows[MetricKeys.TOP_PAGES][0].metadata_["pages"]
    assert [(p["url"], p["time_s"], p["scroll"]) for p in pages] == [
        ("/docs", 120.0, 75.0),
        ("/", 30.0, None),
    ]


async def test_a_backfill_asks_for_every_day_of_it(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = web_answers(monkeypatch, lambda _: httpx.Response(200, json={}))

    result = await (await _collector(async_db_session, monkeypatch)).collect(30)

    assert result.success is True
    [request] = asked
    since, until = map(base.parse_date, request.url.params["date"].split(","))
    assert (until - since).days == 29


async def test_not_set_up_is_skipped_and_no_failure(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Plausible is opt-in: the CLI and the job show it as a notice."""
    asked = web_answers(monkeypatch, _stats)

    result = await (await _collector(async_db_session, monkeypatch, None)).collect()

    assert (result.success, result.skipped, asked) == (True, True, [])
    assert "Not configured" in (result.error or "")


async def test_a_refusal_is_told(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_answers(monkeypatch, lambda _: httpx.Response(401))

    result = await (await _collector(async_db_session, monkeypatch)).collect()

    assert result.success is False
    assert result.error == "Plausible API error: 401"
