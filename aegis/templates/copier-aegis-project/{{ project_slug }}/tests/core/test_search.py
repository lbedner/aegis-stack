"""Web search, for the organization nobody has heard of (#173).

Off without a key, cached hard, and budgeted per day: the cache and the
budget bound how much of a user's pattern ever leaves, which is the
privacy mechanism, not only a cost control. A result is a candidate for
the caller to verify, never a fact.
"""

import pytest

from app.core import search
from app.core.cache import CacheService


@pytest.fixture
def brave(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A fake Brave: records each query it is asked, answers with two hits."""
    asked: list[str] = []

    async def fetch(query: str, *, key: str, limit: int) -> list[search.SearchHit]:
        asked.append(query)
        return [
            search.SearchHit(
                title="Maple Nursing Care Center",
                url="https://www.maplenursingcare.org/about",
                snippet="Skilled nursing in Lakeside, NY",
            ),
            search.SearchHit(url="https://themaple.net/"),
        ]

    monkeypatch.setattr(search, "_brave", fetch)
    cache = CacheService()
    monkeypatch.setattr(search, "get_cache", lambda: cache)
    monkeypatch.setattr(search.settings, "BRAVE_SEARCH_API_KEY", "test-key")
    monkeypatch.setattr(search, "DAILY_BUDGET", 3)
    return asked


class TestSearch:
    async def test_one_cached_search_serves_any_limit_however_it_is_typed(
        self, brave: list[str]
    ) -> None:
        """A first ask for 1 hit must not pin the query to 1 hit for 90 days."""
        first = await search.search("Maple Nursing", limit=1)
        second = await search.search("  maple nursing ", limit=5)

        assert [len(first), len(second)] == [1, 2]
        assert second[0].url == "https://www.maplenursingcare.org/about"
        assert brave == ["Maple Nursing"]

    async def test_no_key_means_off_and_asks_nobody(
        self, brave: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(search.settings, "BRAVE_SEARCH_API_KEY", None)
        assert await search.search("Maple Nursing Care Center") == []
        assert brave == []

    async def test_the_daily_budget_is_a_hard_stop(self, brave: list[str]) -> None:
        for name in ("One", "Two", "Three", "Four", "Five"):
            await search.search(name)
        assert brave == ["One", "Two", "Three"]

    async def test_a_provider_that_fails_finds_nothing_and_is_asked_again(
        self, brave: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A lookup is a convenience, never an outage; and its failure is
        not kept as the answer."""

        async def fails(query: str, *, key: str, limit: int) -> list[search.SearchHit]:
            raise ConnectionError("no route")

        with monkeypatch.context() as down:
            down.setattr(search, "_brave", fails)
            assert await search.search("Maple Nursing") == []
        assert await search.search("Maple Nursing")

    def test_a_candidate_is_the_page_that_matched_not_just_its_host(self) -> None:
        """Live: Maple's page is examplehealthcare.com/maple/, the
        parent company's page for the facility. Cut to the host, confirm()
        checked the parent's home page, which is not theirs (2026-09-23)."""
        hits = [
            search.SearchHit(url="https://examplehealthcare.com/maple/"),
            search.SearchHit(url="https://www.examplehealthcare.com/maple/?utm=x"),
            search.SearchHit(url="http://themaple.net/services.asp"),
        ]
        assert search.candidates(hits) == [
            "examplehealthcare.com/maple/",
            "themaple.net/services.asp",
        ]

    def test_a_directory_is_never_a_candidate(self) -> None:
        """A Yelp page, or the state's facility profile, carries the name
        and address more prominently than the organization's own site, and
        confirm() would accept it as theirs. Directories are dropped first."""
        hits = [
            search.SearchHit(url="https://www.yelp.com/biz/maple-nursing"),
            search.SearchHit(url="https://www.facebook.com/maplenursing"),
            search.SearchHit(
                url="https://health.usnews.com/best-nursing-homes/area/ny/maple"
            ),
            search.SearchHit(
                url="https://profiles.health.ny.gov/nursing_home/view/150357"
            ),
            search.SearchHit(url="https://maplenursingcare.org/"),
        ]
        assert search.candidates(hits) == ["maplenursingcare.org/"]


class TestBravesAnswerIsParsed:
    def test_a_result_becomes_a_search_hit(self) -> None:
        body = {
            "web": {
                "results": [
                    {
                        "title": "The Maple",
                        "url": "https://examplehealthcare.com/maple/",
                        "description": "Skilled nursing",
                        "profile": {"name": "ignored"},
                    }
                ]
            },
            "query": {"original": "Maple"},
        }
        hits = search.parse_brave(body)
        assert hits == [
            search.SearchHit(
                title="The Maple",
                url="https://examplehealthcare.com/maple/",
                snippet="Skilled nursing",
            )
        ]

    def test_an_answer_with_no_web_results_is_no_hits(self) -> None:
        assert search.parse_brave({"type": "search"}) == []
        assert search.parse_brave({"web": {"results": [{"title": "no url"}]}}) == []
