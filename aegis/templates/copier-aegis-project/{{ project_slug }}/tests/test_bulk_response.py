"""
Tests for BulkInsightsResponse model validation and date coercion.
"""

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import pytest

from app.core.config import settings
from app.core.time import short_date
from app.services.insights import utils
from app.services.insights.domains.views import (
    InsightViewService,
    formatting,
    overview,
    stars,
)
from app.services.insights.domains.views.events import group_events, milestones
from app.services.insights.schemas import BulkInsightsResponse


class TestBulkInsightsResponse:
    def test_model_validate_from_json(self) -> None:
        """Constructs from JSON-like dict with string dates."""
        raw = {
            "daily": {
                "clones": [
                    {
                        "date": "2026-04-10T00:00:00",
                        "value": 42.0,
                        "period": "daily",
                        "metric_type_id": 1,
                        "metadata_": {},
                    },
                ]
            },
            "events": {"new_star": []},
            "insight_events": [
                {
                    "date": "2026-04-10T00:00:00",
                    "event_type": "release",
                    "description": "v1.0",
                    "metadata_": {},
                },
            ],
            "sources": [],
            "latest": {"referrers": None},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert len(bulk.daily["clones"]) == 1
        assert len(bulk.insight_events) == 1

    def test_date_coercion_from_string(self) -> None:
        """String dates get coerced to datetime objects via model_post_init."""
        raw = {
            "daily": {
                "clones": [
                    {
                        "date": "2026-04-10T00:00:00",
                        "value": 10.0,
                        "period": "daily",
                        "metric_type_id": 1,
                        "metadata_": {},
                    },
                ]
            },
            "events": {},
            "insight_events": [
                {
                    "date": "2026-04-10T00:00:00",
                    "event_type": "star",
                    "description": "test",
                    "metadata_": {},
                },
            ],
            "sources": [],
            "latest": {},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert isinstance(bulk.daily["clones"][0].date, datetime)
        assert bulk.daily["clones"][0].date == datetime(2026, 4, 10)

        assert isinstance(bulk.insight_events[0].date, datetime)
        assert bulk.insight_events[0].date == datetime(2026, 4, 10)

    def test_datetime_passthrough(self) -> None:
        """Already-datetime dates are not broken by coercion."""
        raw = {
            "daily": {
                "clones": [
                    {
                        "date": datetime(2026, 4, 10),
                        "value": 10.0,
                        "period": "daily",
                        "metric_type_id": 1,
                        "metadata_": {},
                    },
                ]
            },
            "events": {},
            "insight_events": [],
            "sources": [],
            "latest": {},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert isinstance(bulk.daily["clones"][0].date, datetime)
        assert bulk.daily["clones"][0].date == datetime(2026, 4, 10)

    def test_empty_response(self) -> None:
        """Empty data produces valid model."""
        raw = {
            "daily": {},
            "events": {},
            "insight_events": [],
            "sources": [],
            "latest": {},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert bulk.daily == {}
        assert bulk.events == {}
        assert bulk.insight_events == []
        assert bulk.sources == []
        assert bulk.latest == {}

    def test_latest_with_none_values(self) -> None:
        """Latest dict can contain None values."""
        raw = {
            "daily": {},
            "events": {},
            "insight_events": [],
            "sources": [],
            "latest": {"referrers": None, "popular_paths": None},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert bulk.latest["referrers"] is None
        assert bulk.latest["popular_paths"] is None

    def test_attribute_access(self) -> None:
        """Fields accessible via attribute, not dict."""
        raw = {
            "daily": {"clones": []},
            "events": {},
            "insight_events": [],
            "sources": [],
            "latest": {},
        }
        bulk = BulkInsightsResponse.model_validate(raw)

        assert hasattr(bulk, "daily")
        assert bulk.daily["clones"] == []


def test_a_milestone_card_shows_the_record_not_a_figure_in_its_label() -> None:
    """A 14-day record of 12 read "14", and as no higher than the 10 before."""
    events = [
        {
            "date": f"2026-04-{day}T00:00:00",
            "event_type": "milestone_github",
            "description": f"{record} (GitHub 14-Day Clones)",
            "metadata_": {"category": "14d_clones"},
        }
        for day, record in ((10, "10"), (11, "12"))
    ]
    bulk = BulkInsightsResponse.model_validate(
        {
            "daily": {},
            "events": {},
            "insight_events": events,
            "sources": [],
            "latest": {},
        }
    )

    (card,) = milestones(bulk)

    assert (card.value, card.date) == ("12", "April 11, 2026")


# --- What each tab makes of it ------------------------------------------------

TODAY = datetime(2026, 4, 15)


@pytest.fixture
def _on_the_day(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(utils, "today", lambda: TODAY)
    for module in (overview, stars):
        monkeypatch.setattr(module, "utcnow", lambda: TODAY + timedelta(hours=9))


def _rows(by_days_ago: dict[int, Any]) -> list[dict[str, Any]]:
    """A row for each day, oldest first: its value, or what else it tells."""
    return [
        {
            "date": TODAY - timedelta(days=ago),
            "value": 0 if isinstance(told, dict) else told,
            "metadata_": told if isinstance(told, dict) else {},
            "period": "daily",
            "metric_type_id": 1,
        }
        for ago, told in sorted(by_days_ago.items(), reverse=True)
    ]


def _views(
    events: dict[str, dict[int, Any]] | None = None,
    latest: dict[str, Any] | None = None,
    told: Sequence[tuple[int, str, str]] = (),
    **daily: dict[int, Any],
) -> InsightViewService:
    """The tabs of what was collected, by metric and days ago."""
    raw = {
        "daily": {key: _rows(rows) for key, rows in daily.items()},
        "events": {key: _rows(rows) for key, rows in (events or {}).items()},
        "latest": {key: _rows({0: row})[0] for key, row in (latest or {}).items()},
        "insight_events": [
            {
                "date": TODAY - timedelta(days=ago),
                "event_type": kind,
                "description": said,
                "metadata_": {},
            }
            for ago, kind, said in told
        ],
        "sources": [],
    }
    return InsightViewService(BulkInsightsResponse.model_validate(raw))


def _cards(view: Any) -> dict[str, tuple[Any, int | None, str | None]]:
    return {m.label: (m.value, m.change_pct, m.change_label) for m in view.metrics}


# Fourteen days ago is in a 14-day range; 15 to 28 are the ones before it.
TRAFFIC: dict[str, dict[int, Any]] = {
    "clones": {0: 6, 14: 6, 15: 4, 28: 4, 29: 900},
    "unique_cloners": {0: 2, 14: 4, 15: 1, 28: 3, 29: 900},
    "views": {0: 5, 14: 5, 15: 20, 29: 900},
    "unique_visitors": {0: 3, 15: 3, 29: 900},
}


@pytest.mark.usefixtures("_on_the_day")
class TestTabs:
    def test_github_holds_its_range_against_the_one_before(self) -> None:
        paths = [{"path": "/a", "count": 1}, {"path": "/b", "views": 9, "uniques": 2}]
        did = {"push": 1, "creates": 2, "deletes": 3, "issues": 4, "issue_comments": 5}
        did |= {"pull_requests": 6, "pull_request_reviews": 7, "forks": 8, "stars": 9}
        view = _views(
            events={
                "forks": {1: 1, 2: 1, 20: 1, 29: 1},
                "releases": {1: {"tag": "v1"}},
            },
            latest={"popular_paths": {"paths": paths}},
            activity_summary={1: did | {"releases": 1}, 15: did},
            **TRAFFIC,
        ).github()

        assert _cards(view) == {
            "Clones": (12, 50, None),
            "Unique": (6, 50, None),
            "Views": (10, -50, None),
            "Visitors": (3, 0, None),
            "Clone Ratio": ("2.0:1", None, None),
            "Forks": (2, 100, None),
            "Releases": (1, None, None),
        }
        assert [tuple(d.model_dump().values()) for d in view.daily] == [
            ("2026-04-01", 6, 4, 5, 0),
            ("2026-04-15", 6, 2, 5, 3),
        ]
        assert [(p.name, p.views, p.uniques) for p in view.popular_paths] == [
            ("/b", 9, 2),
            ("/a", 1, 0),
        ]
        assert [tuple(a.model_dump().values()) for a in view.activity] == [
            ("2026-04-14", 6, 9, 13, 17, 1)
        ]
        # Sunday first; both days were Wednesdays.
        assert view.unique_cloners_by_weekday == [0, 0, 0, 3, 0, 0, 0]

    def test_of_nothing_every_tab_is_empty(self) -> None:
        views = _views()

        assert views.github().unique_cloners_by_weekday == []
        assert _cards(views.github())["Clone Ratio"][0] == "\u2014"
        assert views.overview().hero is None
        assert {value for value, *_ in _cards(views.overview()).values()} == {0}
        assert _cards(views.pypi())["Bot %"] == ("0%", None, None)
        assert _cards(views.docs())["Avg Duration"] == ("0s", None, None)
        assert (views.docs().spotlights, views.stars().daily) == ([], [])
        assert views.reddit().total == 0

    @pytest.mark.parametrize(
        "kept",
        [
            {
                "github.com": {"views": 2, "uniques": 1},
                "Google": {"views": 5, "uniques": 3},
            },
            {
                "referrers": [
                    {"referrer": "github.com", "count": 2, "uniques": 1},
                    {"domain": "Google", "views": 5, "uniques": 3},
                ]
            },
        ],
        ids=["by-domain", "listed"],
    )
    def test_referrers_are_busiest_first_however_they_were_kept(
        self, kept: dict[str, Any]
    ) -> None:
        found = _views(latest={"referrers": kept}).github().referrers

        assert [tuple(r.model_dump().values()) for r in found] == [
            ("Google", 5, 3, ""),
            ("github.com", 2, 1, "https://github.com"),
        ]

    def test_the_overview_is_a_rate_a_day_and_what_came_last(self) -> None:
        view = _views(
            events={"new_star": {3: 1, 1: 1}},
            latest={"downloads_total": 5000},
            told=[(1, "fork", "One"), (1, "fork", "Two"), (91, "fork", "Old")],
            downloads_daily={0: 40},
            visitors={0: 9, 15: 6},
            **TRAFFIC,
        ).overview()

        assert view.hero is not None
        assert tuple(view.hero.model_dump().values()) == (3.0, 14, 50, 6, 12, 6.0)
        assert _cards(view) == {
            "Stars": (2, None, "+1 yesterday"),
            "PyPI Downloads": (5000, None, "+40 today"),
            "Clones": (12, 50, "+6 today"),
            "Repo Views": (10, -50, "+5 today"),
            "Docs Visitors": (9, 50, None),
        }
        assert [d.clones for d in view.daily] == [6, 6]
        assert [d.value for d in view.stars_daily] == [1, 1, 2, 2]
        # Not grouped: two on one day are two.
        assert {e.description for e in view.events} == {"One", "Two"}

    @pytest.mark.parametrize(
        ("ago", "said"), [(0, "today"), (1, "yesterday"), (2, "2d ago")]
    )
    def test_a_card_says_how_long_ago(self, ago: int, said: str) -> None:
        view = _views(events={"new_star": {ago: 1}}, clones={ago: 7}).overview()

        cards = _cards(view)
        assert (cards["Stars"][2], cards["Clones"][2]) == (f"+1 {said}", f"+7 {said}")

    def test_pypi_counts_people_apart_and_adds_up_the_days(self) -> None:
        seen = {
            "downloads_by_country": ("countries", {"US": 3, "DE": 5}),
            "downloads_by_installer": ("installers", {"uv": 3, "pip": 5}),
            "downloads_by_type": ("types", {"sdist": 3, "wheel": 5}),
        }
        versions = {
            0: {"0.9.0": {"total": 5}, "0.10.0": {"total": 1}},
            1: {"0.9.0": {"total": 2}},
            15: {"0.1.0": {"total": 99}},
        }
        view = _views(
            downloads_daily={0: 60, 14: 40, 15: 50, 29: 900},
            downloads_daily_human={0: 20, 14: 5, 15: 25, 29: 900},
            downloads_by_version={ago: {"versions": v} for ago, v in versions.items()},
            **{
                kind: {0: {of: counts}, 1: {of: counts}, 15: {of: counts}}
                for kind, (of, counts) in seen.items()
            },
        ).pypi()

        assert _cards(view) == {
            "Downloads": (100, 100, None),
            "Avg / Day": (50, 0, None),
            "Avg / Week": (350, 0, None),
            "Avg / Month": (1500, 0, None),
            "Bot %": ("75%", 50, None),
        }
        assert [d.value for d in view.daily] == [40, 60]
        assert [d.value for d in view.daily_human] == [5, 20]
        assert [(c.code, c.value) for c in view.countries] == [("DE", 10), ("US", 6)]
        assert view.top_countries == view.countries
        assert [(i.name, i.value) for i in view.installers] == [("pip", 10), ("uv", 6)]
        assert [(d.name, d.value) for d in view.dist_types] == [
            ("wheel", 10),
            ("sdist", 6),
        ]
        assert [(v.name, v.value) for v in view.versions] == [
            ("0.9.0", 7),
            ("0.10.0", 1),
        ]
        assert view.version_totals == view.versions
        assert view.version_dates == ["2026-04-14", "2026-04-15"]
        assert {s.version: s.values for s in view.version_series} == {
            "0.9.0": [2, 5],
            "0.10.0": [0, 1],
        }

    def test_docs_weigh_a_day_by_who_came(self) -> None:
        """A page's time is each day's by its visitors; a day that told none
        counts for none."""
        guide = {"url": "/docs/guide", "visitors": 30, "pageviews": 40}
        days = {
            0: [
                guide | {"time_s": 100, "bounce_rate": 10, "scroll": 50},
                {"url": "/docs/start", "visitors": 90, "pageviews": 90, "time_s": 5},
            ],
            1: [guide | {"visitors": 10, "time_s": 20}, {"url": "/", "visitors": 500}],
            15: [guide],
        }
        seen = {
            "top_countries": [{"country": "US", "visitors": 4}],
            "top_sources": [
                {"source": "github.com", "visitors": 3},
                {"source": "Direct / None", "visitors": 5},
            ],
        }
        view = _views(
            visitors={0: 10, 1: 10, 15: 10},
            pageviews={0: 30, 1: 10, 15: 10},
            bounce_rate={0: 60, 1: 30, 15: 90},
            avg_duration={0: 100, 1: 50, 15: 25},
            top_pages={
                ago: {"site": "x.dev/", "pages": pages} for ago, pages in days.items()
            },
            **{
                kind: {
                    ago: {"site": "x.dev", kind.removeprefix("top_"): rows}
                    for ago in (0, 1, 15)
                }
                for kind, rows in seen.items()
            },
        ).docs()

        assert _cards(view) == {
            "Visitors": (20, 100, None),
            "Pageviews": (40, 300, None),
            "Views/Visit": (2.0, 100, None),
            "Bounce Rate": ("45%", -50, None),
            "Avg Duration": ("1m 15s", 200, None),
        }
        assert [p.path for p in view.top_pages] == ["/", "/docs/start", "/docs/guide"]
        kept = view.top_pages[-1]
        assert (kept.url, kept.visitors) == ("https://x.dev/docs/guide", 40)
        assert (kept.pageviews, kept.time_s) == (80, 80)
        assert (kept.bounce_rate, kept.scroll) == (10, 50)
        assert view.top_pages[0].time_s is None
        assert [(c.code, c.value) for c in view.top_countries] == [("US", 8)]
        assert [(s.name, s.value, s.url) for s in view.top_sources] == [
            ("Direct / None", 10, ""),
            ("github.com", 6, "https://github.com"),
        ]
        # A front page is not something read.
        assert [(c.label, c.value, c.sublabel) for c in view.spotlights[:2]] == [
            ("Most Read", "Guide", "1m 20s read time"),
            ("Most Visited", "Start", "90 visitors"),
        ]
        assert (view.spotlights[2].label, view.spotlights[2].sublabel) == (
            "Top Country",
            "8 visitors",
        )

    def test_stars_run_from_the_first_and_name_the_newest(self) -> None:
        one = {"username": "one", "location": "Oslo", "company": None}
        view = _views(
            events={"new_star": {0: {}, 6: one | {"username": "two"}, 8: one, 31: one}}
        ).stars(days=9)

        assert [value for value, *_ in _cards(view).values()] == [4, 3, 2]
        assert [d.value for d in view.daily] == [1, 2, 2, *[3] * 6, 4]
        assert [
            (s.username, s.location, s.company, s.date) for s in view.recent_stars
        ] == [
            ("two", "Oslo", "", short_date("2026-04-09")),
            ("one", "Oslo", "", short_date("2026-04-07")),
            ("one", "Oslo", "", short_date("2026-03-15")),
        ]
        assert [(c.name, c.value) for c in view.top_countries] == [("Oslo", 3)]

    def test_a_star_from_an_earlier_year_says_which(self) -> None:
        view = _views(events={"new_star": {600: {"username": "one"}}}).stars(days=9)

        assert [s.date for s in view.recent_stars] == ["Aug 23, 2024"]

    def test_a_reddit_post_says_when_it_peaked_and_where(self) -> None:
        places = [{"code": "OTHER", "name": "Elsewhere", "pct": 9.0}]
        post = {"subreddit": "python", "title": "Hello", "hourly_views_48h": [1, 9, 3]}
        post |= {"comments": 4}
        view = _views(
            events={
                "post_stats": {1: post | {"top_countries": places}, 2: {}, 15: post}
            }
        ).reddit()

        newest, plain = view.posts
        assert view.total == 2
        assert (newest.date, newest.peak_hour) == ("2026-04-14", 2)
        assert newest.comments == 4
        assert newest.description == "r/python \u2014 Hello"
        assert [c.name for c in newest.top_countries] == ["Elsewhere"]
        assert (plain.description, plain.peak_hour, plain.comments) == ("", None, 0)

    def test_a_tab_tells_only_its_own_events_and_offers_each_once(self) -> None:
        told = [(1, "fork", "F"), (2, "fork", "G"), (3, "reddit_post", "R")]
        views = _views(
            events={"releases": {4: {"tag": "v1"}, 5: {}, 15: {"tag": "v0"}}}, told=told
        )

        def said(view: Any) -> tuple[list[str], list[str]]:
            shown = [e.description for e in view.events]
            return shown, [kind.key for kind in view.event_types]

        assert said(views.github()) == (["F", "G", "v1"], ["fork", "release"])
        assert said(views.pypi()) == (["R", "v1"], ["reddit_post", "release"])


@pytest.mark.parametrize(
    ("days", "shown"),
    [
        (30, [("04-07", "v3"), ("04-01", "v2"), ("03-31", "v1")]),
        (31, [("04-07", "v3"), ("03-31", "v1\u2013v2")]),
        (90, [("04-07", "v3"), ("03-31", "v1\u2013v2")]),
        (91, [("04-01", "v2\u2013v3"), ("03-31", "v1")]),
    ],
    ids=["a-day", "a-week", "still-a-week", "a-month"],
)
def test_a_longer_range_puts_more_days_together(
    days: int, shown: list[tuple[str, str]]
) -> None:
    released = {"03-31": "v1", "04-01": "v2", "04-07": "v3"}
    events = [(f"2026-{day}", tag, "release") for day, tag in released.items()]

    grouped = group_events(events, days)

    assert [(day[5:], label) for day, label, *_ in grouped] == shown


@pytest.mark.parametrize(
    ("kind", "labels", "shown"),
    [
        ("star", ["#9 one", "#10 two"], ["\u2b50 #9-#10 (2 events)"]),
        ("star", ["one", "two"], ["\u2b50 (2 stars)"]),
        ("fork", ["one", "two"], ["fork (2)"]),
        # Each says something of its own.
        ("reddit_post", ["one", "two"], ["one", "two"]),
        ("milestone_github", ["804", "900"], ["804", "900"]),
    ],
)
def test_what_a_week_of_one_kind_is_called(
    kind: str, labels: list[str], shown: list[str]
) -> None:
    grouped = group_events([("2026-04-07", label, kind) for label in labels], 90)

    assert [label for _, label, *_ in grouped] == shown


@pytest.mark.parametrize(
    ("of", "told", "written"),
    [
        ("pct", (150, 100), 50),
        ("pct", (5, 0), None),
        ("referrer_url", ("github.com",), "https://github.com"),
        ("referrer_url", ("http://x.io",), "http://x.io"),
        ("referrer_url", ("https://x.io",), "https://x.io"),
        ("referrer_url", ("Google",), ""),
        ("referrer_url", ("Mr. Nobody",), ""),
        ("referrer_url", ("",), ""),
        ("page_url", ("x.dev/", "docs"), "https://x.dev/docs"),
        ("page_url", ("", "/docs"), ""),
        ("page_url", ("x.dev", ""), ""),
        ("page_title", ("/docs/get-started/",), "Get Started"),
        ("page_title", ("/",), "Home"),
        ("pretty_date", ("2026-04-05",), "April 05, 2026"),
        ("semver_tuple", ("0.6.10rc1",), ((0, 6, 10), "rc1")),
        ("semver_tuple", ("dev",), ((0,), "dev")),
    ],
)
def test_how_a_view_writes_things(of: str, told: tuple[Any, ...], written: Any) -> None:
    assert getattr(formatting, of)(*told) == written


@pytest.mark.parametrize(
    ("owner", "repo", "name", "package", "shown"),
    [
        ("", "", "", "", None),
        ("", "", "Mine", "", ("Mine", None, None)),
        # By its repo, and no link to half of one.
        ("", "app", "", "", ("app", None, None)),
        (
            "me",
            "app",
            "Mine",
            "app-py",
            ("Mine", "https://github.com/me/app", "https://pypi.org/project/app-py/"),
        ),
    ],
)
def test_the_project_card_is_what_is_configured(
    monkeypatch: pytest.MonkeyPatch,
    owner: str,
    repo: str,
    name: str,
    package: str,
    shown: tuple[str | None, ...] | None,
) -> None:
    said = {"GITHUB_OWNER": owner, "GITHUB_REPO": repo, "PROJECT_NAME": name}
    said |= {"PROJECT_DESCRIPTION": " It does. ", "PROJECT_HOMEPAGE": "https://x.dev"}
    for key, value in (said | {"PYPI_PACKAGE": package}).items():
        monkeypatch.setattr(settings, f"INSIGHT_{key}", value)
    told = [(400, "star", "one"), (1, "fork", "two"), (2, "forks", "three")]

    card = _views(told=told, pageviews={0: 7}).overview().project

    if shown is None:
        assert card is None
        return
    assert card is not None
    assert (card.name, card.github_url, card.pypi_url) == shown
    assert (card.description, card.homepage_url) == ("It does.", "https://x.dev")
    assert (card.stars, card.forks, card.downloads_total) == (1, 2, None)
    assert (card.docs_pageviews, card.docs_visitors) == (7, None)
