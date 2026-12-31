"""The store's Lua against a real Redis (the ``store`` fixture), and the
search over what it keeps: filters apply to every retained occurrence
before grouping or pagination, and pick sources the way Logs does
(``ui_logs.Picked``)."""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from starlette.datastructures import QueryParams

from app.services.system.errors.models import ErrorSearch
from app.services.system.errors.read import search
from app.services.system.errors.store import ErrorStore, StoreUnavailableError
from tests._error_store import occurrence


def _store(client: Any, stack: str) -> ErrorStore:
    return ErrorStore(
        client, stack, max_occurrences=3, retention_seconds=60, max_bytes=1 << 20
    )


async def _found(store: ErrorStore, query: str) -> set[str]:
    rows, _total = await search(store, QueryParams(query), offset=0, limit=25)
    return {row.latest_id for row in rows}


async def test_atomic_replay_and_equal_looking_real_errors(store: ErrorStore) -> None:
    first = occurrence("a")
    results = await asyncio.gather(*(store.insert(first) for _ in range(8)))
    assert results.count("inserted") == 1
    assert await store.insert(first.model_copy(update={"id": "b"})) == "inserted"
    issues = await store.issues()
    assert len(issues) == 1 and issues[0].count == 2
    assert await store.client.xlen(store.notifications) == 2


async def test_fencing_and_stack_isolation(store: ErrorStore) -> None:
    await store.client.set(store.key("lease"), "owner")
    assert await store.insert(occurrence("a"), token="stale") == "fenced"
    assert await store.insert(occurrence("a"), token="owner") == "inserted"
    assert await _store(store.client, "other-" + uuid4().hex).issues() == []


async def test_count_pruning_updates_summary_and_cannot_resurrect(
    store: ErrorStore,
) -> None:
    events = [occurrence(str(i), seconds=i - 10) for i in range(5)]
    for event in events:
        await store.insert(event)
    issues = await store.issues()
    assert issues[0].count == 3
    assert issues[0].first_seen == events[2].timestamp
    assert issues[0].latest_id == "4"
    assert await store.detail("0") is None
    assert await store.insert(events[0]) == "expired"
    assert await store.client.hlen(store.key("records")) == 3
    assert await store.client.hlen(store.key("search")) == 3
    assert await store.client.zcard(store.key("all")) == 3


async def test_age_pruning_removes_empty_groups(store: ErrorStore) -> None:
    old = occurrence("old", group="old")
    await store.insert(old)
    await store.prune(now=old.timestamp + timedelta(days=8))
    assert await store.issues() == []
    assert await store.detail("old") is None
    assert await store.client.exists(store.key("occurrences:old")) == 0


async def test_pagination_ties_detail_and_size_bound(store: ErrorStore) -> None:
    first = occurrence("a", group="a")
    for group in ("a", "b", "c"):
        await store.insert(first.model_copy(update={"id": group, "fingerprint": group}))
    rows = await store.issues(limit=2)
    assert [row.fingerprint for row in rows] == ["c", "b"]
    assert [row.fingerprint for row in await store.issues(offset=2)] == ["a"]
    assert (await store.detail("a")) == first
    with pytest.raises(ValueError, match="payload limit"):
        await store.insert(first.model_copy(update={"message": "x" * 65536}))


async def test_unavailable_is_controlled() -> None:
    redis = pytest.importorskip("redis.asyncio")
    client = redis.from_url("redis://127.0.0.1:1", socket_connect_timeout=0.1)
    try:
        with pytest.raises(StoreUnavailableError):
            await _store(client, "unavailable").issues()
    finally:
        await client.aclose()


async def test_pruning_drains_multiple_bounded_batches(store: ErrorStore) -> None:
    store.max_occurrences = 200
    first = occurrence("batch", -60)
    for index in range(130):
        await store.insert(first.model_copy(update={"id": str(index)}))
    assert await store.prune(now=first.timestamp + timedelta(days=8)) == 0
    assert await store.client.hlen(store.key("search")) == 0
    assert await store.issues() == []


async def test_the_kept_summaries_and_a_filtered_search_agree(
    store: ErrorStore,
) -> None:
    """No filter reads the summaries each insert keeps; any filter groups
    the search projection itself. One history, one answer either way."""
    store.max_occurrences = 10
    first = occurrence("a", -30)
    for identity, group, seconds in [("a", "x", -30), ("b", "x", -20), ("c", "y", -10)]:
        await store.insert(
            first.model_copy(
                update={
                    "id": identity,
                    "fingerprint": group,
                    "timestamp": first.timestamp + timedelta(seconds=seconds + 30),
                }
            )
        )
    kept, kept_total = await search(store, {}, offset=0, limit=25)
    grouped, grouped_total = await search(store, {"level": "error"}, offset=0, limit=25)
    assert kept_total == grouped_total == 2
    assert kept == grouped


async def test_the_store_keeps_within_its_bytes(store: ErrorStore) -> None:
    """A storm of large tracebacks cannot outgrow the byte budget, whatever
    the count allows: the oldest go first."""
    store.max_occurrences = 100
    store.max_bytes = 20_000
    big = "x" * 4_000
    for i in range(10):
        event = occurrence(str(i), seconds=i - 20)
        await store.insert(event.model_copy(update={"traceback": big}))
    held = int(await store.client.get(store.key("bytes")))
    assert held <= store.max_bytes
    assert await store.detail("0") is None and await store.detail("9") is not None
    kept = await store.client.zrange(store.key("all"), 0, -1)
    measured = 0
    for identity in kept:
        measured += await store.client.hstrlen(store.key("records"), identity)
        measured += await store.client.hstrlen(store.key("search"), identity)
    assert held == measured


async def test_a_store_from_before_the_budget_is_counted_once(
    store: ErrorStore,
) -> None:
    store.max_occurrences = 100
    for i in range(3):
        await store.insert(occurrence(str(i), seconds=i - 10))
    counted = int(await store.client.get(store.key("bytes")))
    await store.client.delete(store.key("bytes"))
    await store.prune()
    assert int(await store.client.get(store.key("bytes"))) == counted


async def test_filtered_counts_cover_history_before_pagination(
    store: ErrorStore,
) -> None:
    first = occurrence("one", -60)
    await store.insert(first)
    await store.insert(first.model_copy(update={"id": "two", "level": "critical"}))
    rows, total = await search(store, {"level": "critical"}, offset=0, limit=25)
    assert total == 1 and rows[0].count == 1 and rows[0].latest_id == "two"
    assert await _found(store, "q=absent") == set()
    assert await _found(store, "q=FAILED") == {"two"}


@pytest.mark.parametrize("read", [("one", "two"), ("two", "one")])
async def test_of_two_errors_at_one_time_the_latest_is_the_unfiltered_lists(
    read: tuple[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Redis hands a hash back in any order. The unfiltered list's sorted
    set breaks a tie by id, and a filter must not change the answer."""
    first = occurrence("one")
    kept = [ErrorSearch.of(first.model_copy(update={"id": i})) for i in read]

    async def searched() -> list[ErrorSearch]:
        return kept

    store = _store(None, "unread")
    monkeypatch.setattr(store, "searched", searched)

    assert await _found(store, "q=failed") == {"two"}


async def test_any_picked_source_keeps_an_error(store: ErrorStore) -> None:
    store.max_occurrences = 10
    first = occurrence("server")
    for identity, app_service, page, container in [
        ("ai-web", "ai", "server", "server-1"),
        ("ai-worker", "ai", "worker", "worker-a"),
        ("cache", None, "redis", "redis-1"),
        ("plain", None, "worker", "worker-b"),
    ]:
        await store.insert(
            first.model_copy(
                update={
                    "id": identity,
                    "fingerprint": identity,
                    "app_service": app_service,
                    "page": page,
                    "container_name": container,
                }
            )
        )
    assert await _found(store, "service=redis&service=server") == {"cache", "ai-web"}
    assert await _found(store, "container=worker-b") == {"plain"}
    assert await _found(store, "app_service=ai") == {"ai-web", "ai-worker"}
    assert await _found(store, "app_service=ai&container=worker-b") == {
        "ai-web",
        "ai-worker",
        "plain",
    }
