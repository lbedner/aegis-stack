"""The in-memory Redis answers rank ranges as Redis does."""

from __future__ import annotations

from tests._fake_redis import FakeRedis


async def test_a_rank_range_reaching_past_the_first_member_removes_nothing() -> None:
    """Below the cap, the traffic middleware's trim (keep the newest 2,000)
    must not drop anything: 1,200 members, ``end`` before the first rank."""
    redis = FakeRedis()
    await redis.zadd("sources", {f"ip-{n}": float(n) for n in range(1200)})

    removed = await redis.zremrangebyrank("sources", 0, -2001)

    assert removed == 0
    assert await redis.zcard("sources") == 1200
