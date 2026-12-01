"""Jobs over many items, for the worker task pattern's ``fan-out`` rule:
each ``_answer`` stands for a model or provider call."""


async def _answer(item: str) -> str:
    return item


async def _answer_each(items: list[str]) -> None:
    for item in items:
        await _answer(item)


async def loops_itself(items: list[str]) -> None:
    """A job that answers every item, one after another."""
    for item in items:
        await _answer(item)


async def hands_a_loop_on(items: list[str]) -> None:
    """A job whose service answers every item, one after another."""
    await _answer_each(items)


async def awaits_in_a_comprehension(items: list[str]) -> None:
    """One after another all the same."""
    _ = [await _answer(item) for item in items]


async def over_a_written_pair() -> None:
    """A fixed handful written in the code (two tiers, three signals) is
    never many items: no task each."""
    for tier in ("anon", "authed"):
        await _answer(tier)


class _Queue:
    async def claim(self, key: str) -> bool:
        return True

    async def invalidate(self, key: str) -> None:
        return None

    async def enqueue_task(self, name: str, item: str) -> None:
        return None


pools = cache = _Queue()


async def fans_out(items: list[str]) -> None:
    """A task per item, queued once each: the queue runs them."""
    for item in items:
        if await cache.claim(item):
            await pools.enqueue_task("answer_task", item)


async def _invalidate_views(item: str) -> None:
    """A project's own wrapper around the cache's bust."""
    await cache.invalidate(item)


async def busts_each_cache(items: list[str]) -> None:
    """Drops each item's cached copy after the one refresh: bookkeeping, as a
    session's commit is, not an item's work."""
    for item in items:
        await cache.invalidate(item)
        await _invalidate_views(item)


async def invalidate_and_answer(item: str) -> None:
    """Named for a bust, but awaits an item's work too."""
    await cache.invalidate(item)
    await _answer(item)


async def answers_behind_a_bust_name(items: list[str]) -> None:
    """A wrapper's name is not what it does: this one answers every item."""
    for item in items:
        await invalidate_and_answer(item)
