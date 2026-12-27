"""
Tests for GitHubEventsCollector: ClickHouse-based event collection.
"""

from types import SimpleNamespace

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import github_events
from app.services.insights.adapters.collectors.github_events import (
    GitHubEventsCollector,
)
from app.services.insights.constants import MetricKeys, SourceKeys
from tests._fake_dns import web_answers
from tests._session import in_turn

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written


def _events(request: httpx.Request) -> httpx.Response:
    """ClickHouse, each query its rows."""
    rows: dict[str, list[list[object]]] = {
        "ForkEvent": [["user1", "2026-04-11"], ["user2", "2026-04-10"]],
        "ReleaseEvent": [["bot", "v1.0.0", "Version 1.0.0", "2026-04-10"]],
        "WatchEvent": [["2026-04-10", 3], ["2026-04-11", 5]],
        # Every type, by day; one nothing is kept for is left out.
        "": [
            ["2026-04-10", "IssuesEvent", 1],
            ["2026-04-11", "PushEvent", 10],
            ["2026-04-11", "PullRequestEvent", 2],
            ["2026-04-11", "GollumEvent", 7],
        ],
    }
    query = request.content.decode()
    assert "repo_name = 'lbedner/aegis-stack'" in query
    return httpx.Response(200, json={"data": next(rows[k] for k in rows if k in query)})


async def _collector(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, repo: str | None = "aegis-stack"
) -> GitHubEventsCollector:
    env = SimpleNamespace(INSIGHT_GITHUB_OWNER="lbedner", INSIGHT_GITHUB_REPO=repo)
    monkeypatch.setattr(github_events, "settings", env)
    await seed_source(db, SourceKeys.GITHUB_EVENTS)
    project = await seed_project_for_collector(db, github_repo=repo)
    return GitHubEventsCollector(db, **collector_kwargs(project))


@in_turn
async def test_what_it_reads_is_kept_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_answers(monkeypatch, _events)
    events = await _collector(async_db_session, monkeypatch)

    first, second = [await events.collect() for _ in range(2)]

    assert first.success and first.source_key == SourceKeys.GITHUB_EVENTS
    assert (first.rows_written, first.rows_skipped) == (7, 0)
    assert (second.success, second.rows_written, second.rows_skipped) == (True, 0, 7)
    rows = await written(async_db_session)
    assert {key: [row.value for row in its] for key, its in rows.items()} == {
        MetricKeys.FORKS: [1, 1],
        MetricKeys.RELEASES: [1],
        MetricKeys.STAR_EVENTS: [3, 5],
        MetricKeys.ACTIVITY_SUMMARY: [1, 12],
    }
    assert [row.metadata_["actor"] for row in rows[MetricKeys.FORKS]] == [
        "user1",
        "user2",
    ]
    assert rows[MetricKeys.RELEASES][0].metadata_["tag"] == "v1.0.0"
    busiest = rows[MetricKeys.ACTIVITY_SUMMARY][1].metadata_
    assert (busiest["push"], busiest["pull_requests"]) == (10, 2)


async def test_it_is_not_collected_without_a_repo(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = web_answers(monkeypatch, _events)

    result = await (await _collector(async_db_session, monkeypatch, None)).collect()

    assert (result.success, asked) == (False, [])
    assert result.error == "Missing INSIGHT_GITHUB_REPO"


async def test_a_refused_query_is_told(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    web_answers(monkeypatch, lambda _: httpx.Response(400))

    result = await (await _collector(async_db_session, monkeypatch)).collect()

    assert result.success is False
    assert "GitHub events collection failed" in (result.error or "")
