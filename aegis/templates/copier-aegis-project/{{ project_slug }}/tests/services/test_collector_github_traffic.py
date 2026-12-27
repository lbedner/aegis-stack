"""
Tests for GitHubTrafficCollector: what it asks GitHub, what it keeps of the
answers, and what it says when there are none.
"""

from collections.abc import Awaitable, Callable
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import base
from app.services.insights.adapters.collectors.github_traffic import (
    GitHubTrafficCollector,
)
from app.services.insights.constants import MetricKeys, SourceKeys
from tests._github import answering

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written

MakeCollector = Callable[..., Awaitable[GitHubTrafficCollector]]

ANSWERS: dict[str, object] = {
    "clones": {
        "count": 50,
        "uniques": 9,
        "clones": [
            {"timestamp": "2026-04-10T00:00:00Z", "count": 30, "uniques": 6},
            {"timestamp": "2026-04-11T00:00:00Z", "count": 20, "uniques": 4},
        ],
    },
    "views": {
        "count": 100,
        "uniques": 21,
        "views": [
            {"timestamp": "2026-04-10T00:00:00Z", "count": 60, "uniques": 15},
            {"timestamp": "2026-04-11T00:00:00Z", "count": 40, "uniques": 10},
        ],
    },
    "referrers": [
        {"referrer": "Google", "count": 50, "uniques": 10},
        {"referrer": "github.com", "count": 30, "uniques": 8},
    ],
    "paths": [{"path": "/a/b", "title": "b", "count": 80, "uniques": 20}],
}


def _traffic(request: httpx.Request) -> httpx.Response:
    """The four traffic endpoints, each its answer."""
    return httpx.Response(200, json=ANSWERS[request.url.path.rpartition("/")[2]])


def _silent(_: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("Network timeout")


@pytest.fixture
def collector(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> MakeCollector:
    """Build it, for a repo that is set up but for what is passed."""

    async def make(**but: str | None) -> GitHubTrafficCollector:
        given: dict[str, str | None] = {
            "github_token": "token123",
            "github_owner": "lbedner",
            "github_repo": "aegis-stack",
        }
        given |= but
        env = {f"INSIGHT_{name.upper()}": value for name, value in given.items()}
        monkeypatch.setattr(base, "settings", SimpleNamespace(**env))
        await seed_source(async_db_session, SourceKeys.GITHUB_TRAFFIC)
        project = await seed_project_for_collector(async_db_session, **given)
        return GitHubTrafficCollector(async_db_session, **collector_kwargs(project))

    return make


async def test_what_it_reads_is_kept_once(
    async_db_session: AsyncSession,
    collector: MakeCollector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = answering(monkeypatch, _traffic)
    traffic = await collector()

    first, second = [await traffic.collect() for _ in range(2)]

    assert first.success and first.source_key == SourceKeys.GITHUB_TRAFFIC
    assert (first.rows_written, first.rows_skipped, first.error) == (14, 0, None)
    assert (second.success, second.rows_written, second.rows_skipped) == (True, 0, 14)
    at = "/repos/lbedner/aegis-stack/traffic"
    assert [request.url.path for request in asked[:4]] == [
        f"{at}/clones",
        f"{at}/views",
        f"{at}/popular/referrers",
        f"{at}/popular/paths",
    ]
    assert {r.headers["Authorization"] for r in asked} == {"Bearer token123"}

    rows = await written(async_db_session)
    assert {key: [row.value for row in its] for key, its in rows.items()} == {
        MetricKeys.CLONES: [30, 20],
        MetricKeys.UNIQUE_CLONERS: [6, 4],
        MetricKeys.VIEWS: [60, 40],
        MetricKeys.UNIQUE_VISITORS: [15, 10],
        # GitHub's own totals, not the days' summed.
        MetricKeys.CLONES_14D: [50],
        MetricKeys.CLONES_14D_UNIQUE: [9],
        MetricKeys.VIEWS_14D: [100],
        MetricKeys.VIEWS_14D_UNIQUE: [21],
        MetricKeys.REFERRERS: [2],
        MetricKeys.POPULAR_PATHS: [1],
    }
    days = [datetime(2026, 4, 10), datetime(2026, 4, 11)]
    assert [row.date for row in rows[MetricKeys.CLONES]] == days
    assert rows[MetricKeys.REFERRERS][0].metadata_ == {
        "Google": {"views": 50, "uniques": 10},
        "github.com": {"views": 30, "uniques": 8},
    }
    assert rows[MetricKeys.POPULAR_PATHS][0].metadata_ == {
        "paths": [{"path": "/a/b", "title": "b", "views": 80, "uniques": 20}]
    }


@pytest.mark.parametrize("missing", ["github_token", "github_owner", "github_repo"])
async def test_it_is_not_collected_without(
    collector: MakeCollector, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    asked = answering(monkeypatch, _traffic)

    result = await (await collector(**{missing: None})).collect()

    assert result.success is False and "Missing" in (result.error or "")
    assert (result.rows_written, result.rows_skipped, asked) == (0, 0, [])


@pytest.mark.parametrize(
    ("answer", "told", "put_off"),
    [
        (lambda _: httpx.Response(403, text="Forbidden"), "403", False),
        (lambda _: httpx.Response(500, text="Internal Server Error"), "500", False),
        (_silent, "Network timeout", False),
        # Asked to come back later is no failure: the next run reads it all.
        (
            lambda _: httpx.Response(429, headers={"retry-after": "1800"}),
            "30 min",
            True,
        ),
    ],
)
async def test_without_an_answer_nothing_is_written(
    async_db_session: AsyncSession,
    collector: MakeCollector,
    monkeypatch: pytest.MonkeyPatch,
    answer: Callable[[httpx.Request], httpx.Response],
    told: str,
    put_off: bool,
) -> None:
    answering(monkeypatch, answer)

    result = await (await collector()).collect()

    assert (result.success, result.skipped) == (put_off, put_off)
    assert told in (result.error or "")
    assert result.rows_written == 0 and await written(async_db_session) == {}
