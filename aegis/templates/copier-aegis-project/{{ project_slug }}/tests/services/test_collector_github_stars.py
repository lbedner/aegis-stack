"""
Tests for GitHubStarsCollector -- GitHub REST API stargazers collection.
"""

from collections.abc import Callable
from datetime import datetime
from unittest.mock import patch

import httpx
import pytest
from app.services.insights.adapters.collectors.github_stars import GitHubStarsCollector
from app.services.insights.constants import MetricKeys, Periods, SourceKeys
from app.services.insights.models import InsightMetric, InsightMetricType, InsightSource

from tests._github import answering
from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _seed_github_stars(
    session: AsyncSession,
) -> tuple[InsightSource, dict[str, InsightMetricType]]:
    """Seed github_stars source with all metric types."""
    source = InsightSource(
        key=SourceKeys.GITHUB_STARS,
        display_name="GitHub Stars",
        collection_interval_hours=24,
        enabled=True,
    )
    session.add(source)
    await session.flush()

    metric_types: dict[str, InsightMetricType] = {}
    mt = InsightMetricType(
        source_id=source.id,  # type: ignore[arg-type]
        key=MetricKeys.NEW_STAR,
        display_name="New Star",
        unit="count",
    )
    session.add(mt)
    await session.flush()
    metric_types[MetricKeys.NEW_STAR] = mt

    return source, metric_types


def _stargazers(
    *logins: str, profiles: int | None = None, then: httpx.Response | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """GitHub with one stargazer a page, each with a profile; after
    ``profiles`` of them, ``then`` (the rate limit spent, if not said)."""
    read: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/stargazers"):
            page = int(request.url.params.get("page", 1))
            star = {
                "user": {"login": logins[page - 1]},
                "starred_at": f"2026-04-{page:02d}T10:30:00Z",
            }
            following = f'<{request.url.copy_set_param("page", page + 1)}>; rel="next"'
            link = {"link": following} if page < len(logins) else {}
            return httpx.Response(200, json=[star], headers=link)
        if len(read) == profiles:
            return then or httpx.Response(429, headers={"retry-after": "1800"})
        read.append(request.url.path)
        login = request.url.path.rpartition("/")[2]
        profile = {"login": login, "followers": 10, "created_at": "2010-01-01T00:00:00Z"}
        return httpx.Response(200, json=profile)

    return answer


# ---------------------------------------------------------------------------
# Tests: GitHubStarsCollector
# ---------------------------------------------------------------------------


class TestGitHubStarsCollectorSuccess:
    """Test successful collection."""

    @pytest.mark.asyncio
    async def test_collect_success(self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
        """Happy path: collect stargazers with profiles."""
        await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_owner="lbedner", github_repo="aegis-stack", github_token="token123")

        answer = _stargazers("user1", "user2")
        answering(monkeypatch, answer)
        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = "token123"
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"

            collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
            result = await collector.collect()

        assert result.success is True
        assert result.source_key == SourceKeys.GITHUB_STARS
        assert result.rows_written > 0

        # Verify metrics were written
        metrics = await async_db_session.exec(select(InsightMetric))
        metric_list = metrics.all()
        assert len(metric_list) > 0
        # Check metadata has profile info
        for metric in metric_list:
            if metric.metadata_:
                assert "username" in metric.metadata_

    @pytest.mark.asyncio
    async def test_collect_missing_config(self, async_db_session: AsyncSession) -> None:
        """Missing token/owner/repo returns error."""
        await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_owner=None, github_repo=None, github_token=None)

        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = None
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"

            collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
            result = await collector.collect()

        assert result.success is False
        assert "Missing" in result.error

    @pytest.mark.asyncio
    async def test_collect_api_error(self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
        """HTTP error from GitHub API is handled gracefully."""
        await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_owner="lbedner", github_repo="aegis-stack", github_token="token123")

        def answer(_: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="Forbidden")

        answering(monkeypatch, answer)
        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = "token123"
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"

            collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
            result = await collector.collect()

        assert result.success is False
        assert "GitHub API error" in result.error

    @pytest.mark.asyncio
    async def test_deduplication(self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
        """Second collect doesn't duplicate existing stars."""
        source, metric_types = await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_owner="lbedner", github_repo="aegis-stack", github_token="token123")
        star_type = metric_types[MetricKeys.NEW_STAR]

        # Pre-populate star #1
        project_kwargs = {'project_id': project.id} if project is not None else {}
        existing_star = InsightMetric(
            date=datetime(2026, 4, 11),
            metric_type_id=star_type.id,  # type: ignore[arg-type]
            value=1.0,  # star number 1
            period=Periods.EVENT,
            metadata_={
                "username": "user1",
                "followers": 10,
                "account_age_years": 15.0,
            },
            **project_kwargs,
        )
        async_db_session.add(existing_star)
        await async_db_session.commit()

        # Collect again with star #1 already in DB
        answer = _stargazers("user1", "user2")
        answering(monkeypatch, answer)
        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = "token123"
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"

            collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
            result = await collector.collect()

        assert result.success is True
        # Star #1 skipped (already in DB), star #2 new
        assert result.rows_skipped == 1
        assert result.rows_written >= 1

        # Verify only 2 star rows (original + new)
        star_metrics = await async_db_session.exec(
            select(InsightMetric).where(InsightMetric.metric_type_id == star_type.id)
        )
        assert len(star_metrics.all()) == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("then", "succeeds"), [(None, True), (httpx.Response(502), False)]
    )
    async def test_a_run_cut_short_keeps_what_was_read(
        self,
        async_db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
        then: httpx.Response | None,
        succeeds: bool,
    ) -> None:
        """The stars read before GitHub said to come back later, or failed,
        are kept, each with its profile, and the next run reads the rest.
        No transaction is open while GitHub is read: a wait would hold
        SQLite's one write lock."""
        _, metric_types = await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_token="token123")
        collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
        logins = ("user1", "user2", "user3")
        open_at_read: list[bool] = []
        cut_short = _stargazers(*logins, profiles=2, then=then)

        def watched(request: httpx.Request) -> httpx.Response:
            if not open_at_read:
                open_at_read.append(async_db_session.in_transaction())
            return cut_short(request)

        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = "token123"
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"
            answering(monkeypatch, watched)
            first = await collector.collect()
            answering(monkeypatch, _stargazers(*logins))
            second = await collector.collect()

        assert open_at_read == [False]
        assert (first.success, first.skipped, first.rows_written) == (succeeds, False, 2)
        assert ("rate limit" if succeeds else "502") in (first.error or "")
        assert (second.rows_written, second.rows_skipped) == (1, 2)
        stars = await async_db_session.exec(
            select(InsightMetric).where(
                InsightMetric.metric_type_id == metric_types[MetricKeys.NEW_STAR].id
            )
        )
        assert [s.metadata_["followers"] for s in stars] == [10, 10, 10]

    @pytest.mark.asyncio
    async def test_a_star_from_an_account_that_is_gone_is_kept(
        self, async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _seed_github_stars(async_db_session)
        project = await seed_project_for_collector(async_db_session, github_token="token123")
        collector = GitHubStarsCollector(async_db_session, **collector_kwargs(project))
        gone = httpx.Response(404)
        with patch(
            "app.services.insights.adapters.collectors.base.settings"
        ) as mock_settings:
            mock_settings.INSIGHT_GITHUB_TOKEN = "token123"
            mock_settings.INSIGHT_GITHUB_OWNER = "lbedner"
            mock_settings.INSIGHT_GITHUB_REPO = "aegis-stack"
            answering(monkeypatch, _stargazers("ghost", profiles=0, then=gone))
            result = await collector.collect()
        assert result.success and result.rows_written == 1
