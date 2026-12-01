"""Clearing history on request, and lazily the entries a read finds expired."""

from typing import Any

from app.components.worker.task_history.shared import (
    _QUEUE_INDEX_PREFIX,
    _TASK_KEY_PREFIX,
)
from app.core.log import logger

# Records deleted per round trip when a queue's history is cleared.
_DELETE_BATCH = 1000


async def clear_queue_history(redis: Any, queue_name: str) -> int:
    """Delete all task history for a queue.

    Removes hash keys and the sorted set index.

    Returns:
        Number of task records deleted.
    """
    index_key = f"{_QUEUE_INDEX_PREFIX}{queue_name}"
    try:
        job_ids = await redis.zrange(index_key, 0, -1)
        keys = [
            f"{_TASK_KEY_PREFIX}{j if isinstance(j, str) else j.decode()}"
            for j in job_ids
        ]
        for start in range(0, len(keys), _DELETE_BATCH):
            await redis.delete(*keys[start : start + _DELETE_BATCH])
        await redis.delete(index_key)
        return len(keys)
    except Exception as e:
        logger.debug(f"Failed to clear queue history: {e}")
        return 0


async def _cleanup_expired_members(redis: Any, index_key: str) -> None:
    """Remove sorted set members whose hash key has expired.

    Uses a pipeline to check existence in a single round trip.
    """
    try:
        members = await redis.zrange(index_key, 0, 99)
        if not members:
            return
        member_strs = [m if isinstance(m, str) else m.decode() for m in members]
        pipe = redis.pipeline(transaction=False)
        for m_str in member_strs:
            pipe.exists(f"{_TASK_KEY_PREFIX}{m_str}")
        results = await pipe.execute()
        expired = [
            m for m, exists in zip(member_strs, results, strict=False) if not exists
        ]
        if expired:
            await redis.zrem(index_key, *expired)
    except Exception:
        pass  # best-effort cleanup
