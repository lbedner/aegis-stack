"""
Tests for PyPICollector: PyPI downloads from ClickHouse.
"""

from types import SimpleNamespace

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import pypi
from app.services.insights.adapters.collectors.pypi import PyPICollector
from app.services.insights.constants import MetricKeys, SourceKeys
from tests._fake_dns import web_answers

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written

_DAY_1, _DAY_2 = "2026-04-10", "2026-04-11"


def _downloads(request: httpx.Request) -> httpx.Response:
    """ClickHouse, each query its rows. A mirror's downloads are nobody's."""
    rows: dict[str, list[list[object]]] = {
        "date, version": [
            [_DAY_1, "1.0.0", "pip", 350],
            [_DAY_2, "1.0.0", "pip", 400],
            [_DAY_2, "1.0.0", "bandersnatch", 50],
            [_DAY_2, "0.9.0", "uv", 100],
        ],
        "date, type": [[_DAY_1, "sdist", 50], [_DAY_2, "bdist_wheel", 350]],
        "date, installer": [
            [_DAY_1, "pip", 450],
            [_DAY_2, "pip", 500],
            [_DAY_2, "bandersnatch", 200],
        ],
        "date, country_code": [
            [_DAY_1, "US", 250],
            [_DAY_2, "US", 300],
            [_DAY_2, "", 100],
        ],
        "sum(count)": [[1_000_000]],
    }
    query = request.content.decode()
    assert "project = 'aegis-stack'" in query
    return httpx.Response(200, json={"data": next(rows[k] for k in rows if k in query)})


async def _collector(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, package: str | None
) -> PyPICollector:
    env = SimpleNamespace(INSIGHT_PYPI_PACKAGE=package)
    monkeypatch.setattr(pypi, "settings", env)
    await seed_source(db, SourceKeys.PYPI)
    project = await seed_project_for_collector(db, pypi_package=package)
    return PyPICollector(db, **collector_kwargs(project))


async def test_what_it_reads_is_kept_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_answers(monkeypatch, _downloads)
    downloads = await _collector(async_db_session, monkeypatch, "aegis-stack")

    first, second = [await downloads.collect() for _ in range(2)]

    assert first.success and first.source_key == SourceKeys.PYPI
    assert (first.rows_written, first.rows_skipped) == (13, 0)
    assert (second.success, second.rows_written, second.rows_skipped) == (True, 0, 13)
    rows = await written(async_db_session)
    assert {key: [row.value for row in its] for key, its in rows.items()} == {
        MetricKeys.DOWNLOADS_TOTAL: [1_000_000],
        MetricKeys.DOWNLOADS_DAILY: [450, 700],
        MetricKeys.DOWNLOADS_DAILY_HUMAN: [450, 500],
        # How many of them there were each day; which, in the metadata.
        MetricKeys.DOWNLOADS_BY_INSTALLER: [1, 2],
        MetricKeys.DOWNLOADS_BY_COUNTRY: [1, 2],
        MetricKeys.DOWNLOADS_BY_VERSION: [1, 2],
        MetricKeys.DOWNLOADS_BY_TYPE: [1, 1],
    }
    last = {key: its[-1].metadata_ for key, its in rows.items()}
    assert last[MetricKeys.DOWNLOADS_BY_COUNTRY]["countries"] == {"US": 300, "XX": 100}
    assert last[MetricKeys.DOWNLOADS_BY_VERSION]["versions"] == {
        "1.0.0": {"total": 450, "human": 400},
        "0.9.0": {"total": 100, "human": 100},
    }


async def test_it_is_not_collected_without_a_package(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = web_answers(monkeypatch, _downloads)

    result = await (await _collector(async_db_session, monkeypatch, None)).collect()

    assert (result.success, asked) == (False, [])
    assert result.error == "Missing INSIGHT_PYPI_PACKAGE"


async def test_a_refused_query_is_told(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_answers(monkeypatch, lambda _: httpx.Response(400))

    result = await (
        await _collector(async_db_session, monkeypatch, "aegis-stack")
    ).collect()

    assert result.success is False
    assert "PyPI collection failed" in (result.error or "")
