"""
Tests for GitHubStarsCollector: stargazers from the GitHub REST API.
"""

from collections.abc import Callable
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.insights.adapters.collectors import base
from app.services.insights.adapters.collectors.github_stars import GitHubStarsCollector
from app.services.insights.constants import MetricKeys, SourceKeys
from app.services.insights.models import InsightEvent
from tests._github import answering
from tests._session import in_turn, rows_of

from ._collector_fixtures import collector_kwargs, seed_project_for_collector
from .test_collector_service import seed_source, written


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
        profile = {
            "login": login,
            "followers": 10,
            "created_at": "2010-01-01T00:00:00Z",
        }
        return httpx.Response(200, json=profile)

    return answer


async def _collector(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, token: str | None = "token123"
) -> GitHubStarsCollector:
    env = SimpleNamespace(
        INSIGHT_GITHUB_TOKEN=token,
        INSIGHT_GITHUB_OWNER="lbedner",
        INSIGHT_GITHUB_REPO="aegis-stack",
    )
    monkeypatch.setattr(base, "settings", env)
    await seed_source(db, SourceKeys.GITHUB_STARS)
    project = await seed_project_for_collector(db, github_token=token)
    return GitHubStarsCollector(db, **collector_kwargs(project))


@in_turn
async def test_what_it_reads_is_kept_once(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(monkeypatch, _stargazers("user1", "user2"))
    stars = await _collector(async_db_session, monkeypatch)

    first, second = [await stars.collect() for _ in range(2)]

    assert first.success and first.source_key == SourceKeys.GITHUB_STARS
    assert (first.rows_written, first.rows_skipped) == (2, 0)
    assert (second.success, second.rows_written, second.rows_skipped) == (True, 0, 2)
    rows = (await written(async_db_session))[MetricKeys.NEW_STAR]
    assert [(r.value, r.metadata_["username"], r.date.day) for r in rows] == [
        (1, "user1", 1),
        (2, "user2", 2),
    ]
    events = await rows_of(async_db_session, InsightEvent)
    assert [event.metadata_["usernames"] for event in events] == [["user1"], ["user2"]]


async def test_it_is_not_collected_without_a_token(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = answering(monkeypatch, _stargazers("user1"))

    result = await (await _collector(async_db_session, monkeypatch, None)).collect()

    assert (result.success, asked) == (False, [])
    assert "Missing" in (result.error or "")


async def test_a_refusal_is_told(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    answering(monkeypatch, lambda _: httpx.Response(403, text="Forbidden"))

    result = await (await _collector(async_db_session, monkeypatch)).collect()

    assert result.success is False
    assert result.error == "GitHub API error: 403 Forbidden"


@pytest.mark.parametrize(
    ("then", "succeeds"), [(None, True), (httpx.Response(502), False)]
)
async def test_a_run_cut_short_keeps_what_was_read(
    async_db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    then: httpx.Response | None,
    succeeds: bool,
) -> None:
    """The stars read before GitHub said to come back later, or failed,
    are kept, each with its profile, and the next run reads the rest.
    No transaction is open while GitHub is read: a wait would hold
    SQLite's one write lock."""
    stars = await _collector(async_db_session, monkeypatch)
    logins = ("user1", "user2", "user3")
    open_at_read: list[bool] = []
    cut_short = _stargazers(*logins, profiles=2, then=then)

    def watched(request: httpx.Request) -> httpx.Response:
        if not open_at_read:
            open_at_read.append(async_db_session.in_transaction())
        return cut_short(request)

    answering(monkeypatch, watched)
    first = await stars.collect()
    answering(monkeypatch, _stargazers(*logins))
    second = await stars.collect()

    assert open_at_read == [False]
    assert (first.success, first.skipped, first.rows_written) == (succeeds, False, 2)
    assert ("rate limit" if succeeds else "502") in (first.error or "")
    assert (second.rows_written, second.rows_skipped) == (1, 2)
    rows = (await written(async_db_session))[MetricKeys.NEW_STAR]
    assert [row.metadata_["followers"] for row in rows] == [10, 10, 10]


async def test_a_star_from_an_account_that_is_gone_is_kept(
    async_db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = httpx.Response(404)
    answering(monkeypatch, _stargazers("ghost", profiles=0, then=gone))

    result = await (await _collector(async_db_session, monkeypatch)).collect()

    assert result.success and result.rows_written == 1
