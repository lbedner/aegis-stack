"""Where an API load test's results are kept: Redis when there is one,
nowhere otherwise. One home for the CLI, the API and Overseer."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from app.core.key_family import KeyFamily
from app.services.load_test.api.models import (
    APILoadTestResult,
)
from app.services.load_test.common.storage import RedisResultStore

KEY_PREFIX = "api_load_test"

REDIS_KEYS = (
    KeyFamily(
        f"{KEY_PREFIX}:results:*",
        "string",
        "API load test results",
        "One JSON blob per result; kept a day",
        "API load tests",
    ),
    KeyFamily(
        f"{KEY_PREFIX}:recent",
        "zset",
        "API load test recency",
        "Recent result ids by time, the index list_recent reads",
        "API load tests",
        columns=("Test id", "Timestamp"),
        holds="test",
    ),
)


def _redis_client() -> Any | None:
    """Construct a redis.asyncio client from project config; ``None`` if
    Redis isn't configured/available."""
    try:
        import redis.asyncio as aioredis

        from app.core.config import settings

        redis_url = getattr(settings, "redis_url_effective", None)
        if not redis_url:
            return None
        return aioredis.from_url(redis_url)
    except Exception:
        return None


def make_store() -> RedisResultStore[APILoadTestResult] | None:
    """Construct a Redis-backed store; ``None`` if Redis isn't available.

    Mockable seam: tests patch this (or the service class) to skip the
    storage path entirely. The redis client is owned by ``with_store``,
    not by the store itself, so it can be closed cleanly at the end of
    the operation.
    """
    client = _redis_client()
    if client is None:
        return None
    return RedisResultStore(
        redis=client,
        key_prefix=KEY_PREFIX,
        result_model=APILoadTestResult,
    )


T = TypeVar("T")


async def with_store(
    op: Callable[[RedisResultStore[APILoadTestResult] | None], Awaitable[T]],
) -> T:
    """Run ``op`` with a store, ensuring the underlying redis client is
    closed cleanly inside the event loop.

    Without this, the redis client's ``__del__`` fires during interpreter
    shutdown when the asyncio loop has already closed, producing an ugly
    ``RuntimeError: Event loop is closed`` traceback.
    """
    store = make_store()
    try:
        return await op(store)
    finally:
        if store is not None:
            await store.aclose()
