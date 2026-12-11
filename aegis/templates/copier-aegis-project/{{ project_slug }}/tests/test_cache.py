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

import asyncio

import pytest

from app.core.cache import CacheService
from tests._fake_redis import on_fake_redis


class TestCacheService:
    @pytest.mark.asyncio
    async def test_set_and_get(self) -> None:
        cache = CacheService()
        await cache.set("key1", {"data": 42})
        assert await cache.get("key1") == {"data": 42}

    @pytest.mark.asyncio
    async def test_get_missing_key_returns_none(self) -> None:
        cache = CacheService()
        assert await cache.get("nonexistent") is None

    @pytest.mark.asyncio
    async def test_ttl_expiry(self) -> None:
        cache = CacheService()
        await cache.set("key1", "value", ttl=0)
        await asyncio.sleep(0.01)
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_default_ttl(self) -> None:
        cache = CacheService(default_ttl=1)
        await cache.set("key1", "value")
        assert await cache.get("key1") == "value"
        await asyncio.sleep(1.1)
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_invalidate(self) -> None:
        cache = CacheService()
        await cache.set("key1", "value")
        await cache.invalidate("key1")
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_invalidate_missing_key_no_error(self) -> None:
        cache = CacheService()
        await cache.invalidate("nonexistent")  # should not raise

    @pytest.mark.asyncio
    async def test_clear(self) -> None:
        cache = CacheService()
        await cache.set("a", 1)
        await cache.set("b", 2)
        await cache.clear()
        assert await cache.get("a") is None
        assert await cache.get("b") is None

    @pytest.mark.asyncio
    async def test_overwrite_existing_key(self) -> None:
        cache = CacheService()
        await cache.set("key1", "old")
        await cache.set("key1", "new")
        assert await cache.get("key1") == "new"

    @pytest.mark.asyncio
    async def test_custom_ttl_overrides_default(self) -> None:
        cache = CacheService(default_ttl=300)
        await cache.set("key1", "value", ttl=0)
        await asyncio.sleep(0.01)
        assert await cache.get("key1") is None

    @pytest.mark.asyncio
    async def test_set_ttl_zero_deletes_existing_key(self) -> None:
        """``ttl=0`` after a normal set must remove the key, not write a
        stale entry that lingers until the next read."""
        cache = CacheService()
        await cache.set("key1", "value", ttl=60)
        assert await cache.get("key1") == "value"
        await cache.set("key1", "newer", ttl=0)
        # No write, no leftover from the previous set — the key is gone.
        assert await cache.get("key1") is None
        # And the underlying store has dropped the entry entirely, not
        # just marked it stale.
        assert "key1" not in cache._store  # type: ignore[operator]

    @pytest.mark.asyncio
    async def test_set_negative_ttl_deletes_existing_key(self) -> None:
        cache = CacheService()
        await cache.set("key1", "value", ttl=60)
        await cache.set("key1", "newer", ttl=-1)
        assert await cache.get("key1") is None
        assert "key1" not in cache._store  # type: ignore[operator]

    @pytest.mark.asyncio
    async def test_invalidate_prefix_dict_backend(self) -> None:
        """Prefix invalidation works on the dict path too."""
        cache = CacheService()
        await cache.set("view:1:overview:7", "a")
        await cache.set("view:1:github:14", "b")
        await cache.set("view:2:overview:7", "c")
        removed = await cache.invalidate_prefix("view:1:")
        assert removed == 2
        assert await cache.get("view:1:overview:7") is None
        assert await cache.get("view:1:github:14") is None
        assert await cache.get("view:2:overview:7") == "c"


class TestCacheInspection:
    """What the Overseer's Cache view reads: every entry's size and time
    left, and per-family hits and misses (this process only)."""

    @pytest.mark.asyncio
    async def test_entries_carry_size_and_time_left(self) -> None:
        cache = CacheService()
        await cache.set("insights:project:7", {"stars": 12}, ttl=300)
        entries, truncated = await cache.entries()
        assert truncated is False
        (entry,) = entries
        assert entry.key == "insights:project:7"
        assert entry.size > 0 and 0 < entry.ttl <= 300

    @pytest.mark.asyncio
    async def test_expired_entries_are_not_listed(self) -> None:
        cache = CacheService()
        await cache.set("gone", 1, ttl=1)
        await asyncio.sleep(1.1)
        assert (await cache.entries())[0] == []

    @pytest.mark.asyncio
    async def test_a_large_cache_is_sampled(self) -> None:
        cache = CacheService()
        for i in range(5):
            await cache.set(f"k:{i}", i)
        entries, truncated = await cache.entries(limit=3)
        assert len(entries) == 3 and truncated is True

    @pytest.mark.asyncio
    async def test_hits_misses_and_sets_are_counted_per_family(self) -> None:
        cache = CacheService()
        await cache.set("insights:project:7", 1)
        await cache.get("insights:project:7")
        await cache.get("insights:project:8")
        stats = cache.stats()["insights:project"]
        assert (stats.hits, stats.misses, stats.sets) == (1, 1, 1)

    def test_the_backend_names_itself(self) -> None:
        assert CacheService().backend_name == "memory"


class TestValuesWithPrefix:
    """Every live value under a prefix, for records kept one per key (the
    Server page's connection history)."""

    async def test_returns_live_values_under_the_prefix(self) -> None:
        cache = CacheService()
        await cache.set("connections:record:a", {"n": 1}, ttl=60)
        await cache.set("connections:record:b", {"n": 2}, ttl=60)
        await cache.set("connections:recent:x", "a", ttl=60)
        await cache.set("other:key", 3, ttl=60)
        assert await cache.values_with_prefix("connections:record:") == {
            "connections:record:a": {"n": 1},
            "connections:record:b": {"n": 2},
        }

    async def test_skips_expired_values(self, monkeypatch: pytest.MonkeyPatch) -> None:
        cache = CacheService()
        await cache.set("connections:record:old", {"n": 1}, ttl=1)
        monkeypatch.setattr("app.core.cache.time.time", lambda: 10**12)
        assert await cache.values_with_prefix("connections:record:") == {}


class TestClaims:
    """One process of many takes a periodic job each round."""

    async def test_a_claim_holds_until_it_expires(self) -> None:
        cache = CacheService()
        assert await cache.claim("series-claim:a", ttl=60) is True
        assert await cache.claim("series-claim:a", ttl=60) is False


class TestCappedLists:
    """A list a key, newest first, keeping only its newest entries: one
    step whoever writes it (each process's requests, kept to replay), and
    each push says what it pushed out."""

    @pytest.mark.parametrize("backend", ["memory", "redis"])
    async def test_it_keeps_the_newest_first_and_drops_the_rest(
        self, backend: str
    ) -> None:
        cache = CacheService()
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
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = CacheService()
        await cache.push("replays:recent", 1, keep=5, ttl=1)
        monkeypatch.setattr("app.core.cache.time.time", lambda: 10**12)
        assert await cache.listed("replays:recent") == []


class TestCounts:
    """A number a key that every process adds to in one step, lapsing a
    while after it was first counted: what a cap across processes counts."""

    @pytest.mark.parametrize("backend", ["memory", "redis"])
    async def test_each_count_adds_and_says_the_total(self, backend: str) -> None:
        cache = CacheService()
        if backend == "redis":
            on_fake_redis(cache)
        totals = [await cache.count("limit:a", by, ttl=60) for by in (1, 2, -1)]
        assert totals == [1, 3, 2]
        assert await cache.count("limit:b", 0, ttl=60) == 0

    async def test_a_count_lapses_from_its_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cache = CacheService()
        await cache.count("limit:a", 1, ttl=1)
        monkeypatch.setattr("app.core.cache.time.time", lambda: 10**12)
        assert await cache.count("limit:a", 1, ttl=1) == 1


class TestUnreadableEntries:
    """A value pickled by another build (a class since renamed or moved,
    or one this build does not have yet) is no reading: dropped, so the
    one who asked takes a fresh one instead of failing."""

    @pytest.mark.asyncio
    async def test_a_value_this_build_cannot_unpickle_is_dropped(self) -> None:
        dropped: list[str] = []

        class Redis:
            async def get(self, key: str) -> bytes:
                # A class from a module this build does not have.
                return b"cgone.module\nThing\n(tR."

            async def delete(self, key: str) -> None:
                dropped.append(key)

        cache = CacheService()
        cache._redis = Redis()  # type: ignore[assignment]
        assert await cache.get("series-latest:redis-keyspace") is None
        assert dropped == ["series-latest:redis-keyspace"]


async def test_a_read_through_the_cache_computes_once() -> None:
    cache = CacheService()
    asked: list[str] = []

    async def compute() -> list[int]:
        asked.append("asked")
        return []  # kept as it is: an empty answer is still an answer

    first = await cache.read_through("files:docs", compute, 60)
    again = await cache.read_through("files:docs", compute, 60)

    assert first == again == []
    assert asked == ["asked"]


async def test_a_none_is_kept_only_where_asked() -> None:
    cache = CacheService()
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
