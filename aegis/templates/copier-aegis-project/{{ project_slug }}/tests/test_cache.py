"""
Tests for CacheService (in-memory dict backend).

All ops are async. These tests exercise the dict-backed path
directly. The Redis-backed singleton is bypassed for the test
session via the ``_no_real_redis`` fixture in
``tests/conftest.py`` — Redis clients bind to an event loop at
import, and pytest-asyncio creates a fresh loop per test, so
running tests through the live Redis singleton breaks. Adding
Redis coverage would need a dedicated test module that opts out
of that fixture.
"""

from collections.abc import AsyncIterator, Callable
import time

import pytest

from app.core.cache import CacheEntry, CacheService
from tests._fake_redis import _Pipeline, on_fake_redis


@pytest.fixture
def cache() -> CacheService:
    return CacheService()


@pytest.fixture
def wait(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """``wait(seconds)``: the cache's clock that much later."""

    def _wait(seconds: float) -> None:
        now = time.time() + seconds
        monkeypatch.setattr("app.core.cache.time.time", lambda: now)

    return _wait


class TestCacheService:
    async def test_a_value_is_kept_until_replaced_or_removed(
        self, cache: CacheService
    ) -> None:
        assert await cache.get("key1") is None
        await cache.set("key1", {"data": 42})
        assert await cache.get("key1") == {"data": 42}
        await cache.set("key1", "new")
        assert await cache.get("key1") == "new"
        for _ in range(2):  # the second has nothing to remove: no error
            await cache.invalidate("key1")
            assert await cache.get("key1") is None

    @pytest.mark.parametrize("ttl", [None, 1])
    async def test_a_value_lapses_after_its_ttl(
        self, wait: Callable[[float], None], ttl: int | None
    ) -> None:
        """Its own, else the cache's default."""
        cache = CacheService(default_ttl=1 if ttl is None else 300)
        await cache.set("key1", "value", ttl=ttl)
        assert await cache.get("key1") == "value"
        wait(1.1)
        assert (await cache.entries())[0] == []
        assert await cache.get("key1") is None

    @pytest.mark.parametrize("ttl", [0, -1])
    async def test_no_ttl_left_removes_the_key(
        self, cache: CacheService, ttl: int
    ) -> None:
        """Not a stale entry that lingers until the next read: neither the
        new value nor the one before it."""
        await cache.set("key1", "value", ttl=60)
        await cache.set("key1", "newer", ttl=ttl)
        assert "key1" not in cache._store  # type: ignore[operator]
        assert await cache.get("key1") is None

    async def test_a_prefix_or_everything_is_removed_at_once(
        self, cache: CacheService
    ) -> None:
        for key in ("view:1:overview:7", "view:1:github:14", "view:2:overview:7"):
            await cache.set(key, key)
        assert await cache.invalidate_prefix("view:1:") == 2
        assert await cache.values_with_prefix("") == {
            "view:2:overview:7": "view:2:overview:7"
        }
        await cache.clear()
        assert await cache.values_with_prefix("") == {}


class _KeptKeys:
    """A Redis holding these keys: each one's size and seconds left, None
    and -2 for one that lapsed since it was listed."""

    def __init__(self, kept: dict[str, tuple[int | None, int]]) -> None:
        self.kept = {key.encode(): said for key, said in kept.items()}

    async def scan_iter(self, count: int) -> AsyncIterator[bytes]:
        for key in self.kept:
            yield key

    async def memory_usage(self, key: bytes) -> int | None:
        return self.kept[key][0]

    async def ttl(self, key: bytes) -> int:
        return self.kept[key][1]

    def pipeline(self, transaction: bool = True) -> _Pipeline:
        return _Pipeline(self)  # type: ignore[arg-type]


class TestCacheInspection:
    """What the Overseer's Cache view reads: every entry's size and time
    left, and per-family hits and misses (this process only)."""

    async def test_entries_carry_size_and_time_left(self, cache: CacheService) -> None:
        await cache.set("insights:project:7", {"stars": 12}, ttl=300)
        entries, truncated = await cache.entries()
        assert truncated is False
        (entry,) = entries
        assert entry.key == "insights:project:7"
        assert entry.size > 0 and 0 < entry.ttl <= 300
        assert cache.backend_name == "memory"

    async def test_a_large_cache_is_sampled(self, cache: CacheService) -> None:
        for i in range(5):
            await cache.set(f"k:{i}", i)
        entries, truncated = await cache.entries(limit=3)
        assert len(entries) == 3 and truncated is True
        entries, truncated = await cache.entries(limit=5)
        assert len(entries) == 5 and truncated is False

    @pytest.mark.parametrize(
        ("limit", "listed", "more"),
        [(4, ["a:1", "b:1", "b:2"], False), (2, ["a:1"], True), (0, [], True)],
    )
    async def test_redis_is_asked_each_keys_size_and_time_left(
        self, cache: CacheService, limit: int, listed: list[str], more: bool
    ) -> None:
        kept = {"a:1": (120, 30), "gone": (None, -2), "b:1": (64, 0), "b:2": (9, 5)}
        cache._redis, cache._store = _KeptKeys(kept), None

        assert await cache.entries(limit) == (
            [CacheEntry(key, *map(float, kept[key])) for key in listed],
            more,
        )

    async def test_hits_misses_and_sets_are_counted_per_family(
        self, cache: CacheService
    ) -> None:
        await cache.set("insights:project:7", 1)
        await cache.get("insights:project:7")
        await cache.get("insights:project:8")
        await cache.get("insights:project:9")
        await cache.push("insights:project:list", 1, keep=2, ttl=60)
        stats = cache.stats()["insights:project"]
        assert (stats.hits, stats.misses, stats.sets) == (1, 2, 2)
        assert stats.hit_rate == 33.3


class TestValuesWithPrefix:
    """Every live value under a prefix, for records kept one per key (the
    Server page's connection history)."""

    async def test_returns_live_values_under_the_prefix(
        self, cache: CacheService
    ) -> None:
        await cache.set("connections:record:a", {"n": 1}, ttl=60)
        await cache.set("connections:record:b", {"n": 2}, ttl=60)
        await cache.set("connections:recent:x", "a", ttl=60)
        await cache.set("other:key", 3, ttl=60)
        assert await cache.values_with_prefix("connections:record:") == {
            "connections:record:a": {"n": 1},
            "connections:record:b": {"n": 2},
        }

    async def test_skips_expired_values(
        self, cache: CacheService, wait: Callable[[float], None]
    ) -> None:
        await cache.set("connections:record:old", {"n": 1}, ttl=1)
        wait(1.1)
        assert await cache.values_with_prefix("connections:record:") == {}


class TestClaims:
    """One process of many takes a periodic job each round."""

    async def test_a_claim_holds_until_it_expires(self, cache: CacheService) -> None:
        assert await cache.claim("series-claim:a", ttl=60) is True
        assert await cache.claim("series-claim:a", ttl=60) is False


class TestCappedLists:
    """A list a key, newest first, keeping only its newest entries: one
    step whoever writes it (each process's requests, kept to replay), and
    each push says what it pushed out."""

    @pytest.mark.parametrize("backend", ["memory", "redis"])
    async def test_it_keeps_the_newest_first_and_drops_the_rest(
        self, cache: CacheService, backend: str
    ) -> None:
        if backend == "redis":
            on_fake_redis(cache)
        pushed_out = [
            await cache.push("replays:recent", value, keep=2, ttl=60)
            for value in ({"n": 1}, {"n": 2}, {"n": 3})
        ]
        assert await cache.listed("replays:recent") == [{"n": 3}, {"n": 2}]
        assert await cache.listed("replays:recent", newest=1) == [{"n": 3}]
        assert pushed_out == [[], [], [{"n": 1}]]
        assert await cache.listed("replays:none") == []

    async def test_it_lapses_a_while_after_the_last_push(
        self, cache: CacheService, wait: Callable[[float], None]
    ) -> None:
        await cache.push("replays:recent", 1, keep=5, ttl=1)
        wait(1.1)
        assert await cache.listed("replays:recent") == []


class TestCounts:
    """A number a key that every process adds to in one step, lapsing a
    while after it was first counted: what a cap across processes counts."""

    @pytest.mark.parametrize("backend", ["memory", "redis"])
    async def test_each_count_adds_and_says_the_total(
        self, cache: CacheService, backend: str
    ) -> None:
        if backend == "redis":
            on_fake_redis(cache)
        totals = [await cache.count("limit:a", by, ttl=60) for by in (1, 2, -1)]
        assert totals == [1, 3, 2]
        assert await cache.count("limit:b", 0, ttl=60) == 0

    async def test_a_count_lapses_from_its_first(
        self, cache: CacheService, wait: Callable[[float], None]
    ) -> None:
        await cache.count("limit:a", 1, ttl=1)
        wait(1.1)
        assert await cache.count("limit:a", 1, ttl=1) == 1


class TestUnreadableEntries:
    """A value pickled by another build (a class since renamed or moved,
    or one this build does not have yet) is no reading: dropped, so the
    one who asked takes a fresh one instead of failing."""

    async def test_a_value_this_build_cannot_unpickle_is_dropped(
        self, cache: CacheService
    ) -> None:
        dropped: list[str] = []

        class Redis:
            async def get(self, key: str) -> bytes:
                # A class from a module this build does not have.
                return b"cgone.module\nThing\n(tR."

            async def delete(self, key: str) -> None:
                dropped.append(key)

        cache._redis = Redis()  # type: ignore[assignment]
        assert await cache.get("series-latest:redis-keyspace") is None
        assert dropped == ["series-latest:redis-keyspace"]


async def test_a_read_through_the_cache_computes_once(cache: CacheService) -> None:
    asked: list[str] = []

    async def compute() -> list[int]:
        asked.append("asked")
        return []  # kept as it is: an empty answer is still an answer

    first = await cache.read_through("files:docs", compute, 60)
    again = await cache.read_through("files:docs", compute, 60)

    assert first == again == []
    assert asked == ["asked"]


async def test_a_none_is_kept_only_where_asked(cache: CacheService) -> None:
    asked: list[str] = []

    async def compute() -> None:
        asked.append("asked")

    for _ in range(2):
        assert await cache.read_through("a", compute, 60, keep_none=True) is None
        assert await cache.read_through("b", compute, 60) is None

    assert asked == ["asked"] * 3  # "a" once, "b" every time


async def test_a_cache_that_does_not_answer_costs_the_compute_never_the_read() -> None:
    class Down(CacheService):
        async def get(self, key: str) -> None:
            raise ConnectionError("no Redis")

    async def compute() -> int:
        return 3

    assert await Down().read_through("files:docs", compute, 60) == 3
