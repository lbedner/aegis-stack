"""
Tests for RedditCollector: Reddit post tracking.
"""

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors.reddit import RedditCollector
from app.services.insights.constants import MetricKeys, SourceKeys
from app.services.insights.models import InsightEvent
from tests._fake_dns import web_answers
from tests._session import in_turn, rows_of

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written

URL = "https://reddit.com/r/Python/comments/abc123/announcing_aegis_stack"


@pytest.fixture
async def reddit(async_db_session: AsyncSession) -> RedditCollector:
    await seed_source(async_db_session, SourceKeys.REDDIT)
    project = await seed_project_for_collector(async_db_session)
    return RedditCollector(async_db_session, **collector_kwargs(project))


@in_turn
async def test_a_post_added_again_adds_its_stats_and_no_second_event(
    async_db_session: AsyncSession,
    reddit: RedditCollector,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upvotes = iter([150, 200])

    def post(_: httpx.Request) -> httpx.Response:
        stats = {
            "id": "abc123",
            "subreddit": "Python",
            "title": "Announcing Aegis Stack",
            "ups": next(upvotes),
            "num_comments": 25,
            "created_utc": 1712900000,
        }
        listing = {"data": {"children": [{"data": stats}]}}
        return httpx.Response(200, json=[listing])

    asked = web_answers(monkeypatch, post)

    results = [await reddit.add_post(URL) for _ in range(2)]

    assert str(asked[0].url) == f"{URL}.json"
    assert [(r.success, r.source_key, r.rows_written) for r in results] == [
        (True, SourceKeys.REDDIT, 1)
    ] * 2
    stats = (await written(async_db_session))[MetricKeys.POST_STATS]
    assert [row.value for row in stats] == [150, 200]
    assert {(r.metadata_["post_id"], r.metadata_["comments"]) for r in stats} == {
        ("abc123", 25)
    }
    [event] = await rows_of(async_db_session, InsightEvent)
    assert event.event_type == "reddit_post" and "Python" in event.description
    assert event.metadata_["post_id"] == "abc123"


@pytest.mark.parametrize(
    ("answer", "told"),
    [
        (httpx.Response(404), "Reddit API error: 404"),
        (httpx.Response(200, json=[{"data": {}}]), "Failed to parse Reddit response"),
    ],
)
async def test_a_post_that_cannot_be_read_is_told(
    async_db_session: AsyncSession,
    reddit: RedditCollector,
    monkeypatch: pytest.MonkeyPatch,
    answer: httpx.Response,
    told: str,
) -> None:
    web_answers(monkeypatch, lambda _: answer)

    result = await reddit.add_post(URL)

    assert result.success is False and told in (result.error or "")
    assert await written(async_db_session) == {}


async def test_it_is_collected_on_demand_only(reddit: RedditCollector) -> None:
    result = await reddit.collect()

    assert result.success is True
    assert "on-demand" in (result.error or "")
