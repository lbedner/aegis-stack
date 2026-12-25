"""The tests of a service that takes a session: what its reads find, and what
running its work again changes. The routes' are in ``tests/_crud.py``.

A test class says how, ``class TestActiveBills(Finds)``; the bases hold the
tests. What only this one does is a test of its own in the same class.
"""

from collections.abc import Collection
from typing import Any, ClassVar

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from tests._session import in_turn, rows_of


class Finds:
    """A read of what is in one place and not another: an owner's rows, a
    budget's, the one with an id. One of totals is tested by hand."""

    async def places(self, db: AsyncSession) -> tuple[Any, Any]:
        """Two that the read keeps apart. By default two owners the suite
        seeds; override it for two budgets, two months."""
        return 1, 2

    async def put(self, db: AsyncSession, place: Any) -> Any:
        """A row in ``place`` that the read should find, another each time."""
        raise NotImplementedError

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        """The ids of what the read finds in ``place``. ``row`` is one put
        somewhere, for a read that asks for it by id."""
        raise NotImplementedError

    async def delete(self, db: AsyncSession, row: Any) -> None:
        """Mark one deleted. Override it where the app does it otherwise."""
        if not hasattr(row, "deleted_at"):
            pytest.skip("a deleted row is not kept")
        row.deleted_at = utcnow()
        db.add(row)
        await db.flush()

    @in_turn
    async def test_it_finds_what_is_there_and_nothing_from_elsewhere(
        self, async_db_session: AsyncSession
    ) -> None:
        db = async_db_session
        here, there = await self.places(db)
        row = await self.put(db, here)

        found = [list(await self.find(db, place, row)) for place in (here, there)]
        other = await self.put(db, there)
        both = [
            list(await self.find(db, here, row)),
            list(await self.find(db, there, other)),
        ]

        assert found == [[row.id], []]
        assert both == [[row.id], [other.id]]

    @in_turn
    async def test_a_deleted_one_is_not_found(
        self, async_db_session: AsyncSession
    ) -> None:
        db = async_db_session
        here, _ = await self.places(db)
        gone, left = [await self.put(db, here) for _ in range(2)]
        before = gone.id in await self.find(db, here, gone)

        await self.delete(db, gone)

        after = [row.id in await self.find(db, here, row) for row in (gone, left)]
        assert (before, after) == (True, [False, True])


class Reruns:
    """Work that may run again over what it has done: a job, a sync, an
    import. Override ``given`` to put what it works on. A job that opens its
    own session is handed the test's (``opens`` in ``tests/_session.py``)."""

    # Every table it writes, and what of a row a rerun may change.
    writes: ClassVar[tuple[Any, ...]]
    touches: ClassVar[set[str]] = {"updated_at"}

    async def given(self, db: AsyncSession) -> None:
        """What is there before it runs."""

    async def run(self, db: AsyncSession) -> None:
        raise NotImplementedError

    async def rows(self, db: AsyncSession) -> list[Any]:
        """What it has written, as it stands."""
        await db.flush()
        return [
            [row.model_dump(exclude=self.touches) for row in await rows_of(db, model)]
            for model in self.writes
        ]

    @in_turn
    async def test_run_again_it_changes_nothing(
        self, async_db_session: AsyncSession
    ) -> None:
        await self.given(async_db_session)
        before = await self.rows(async_db_session)
        await self.run(async_db_session)
        once = await self.rows(async_db_session)

        await self.run(async_db_session)

        assert once != before, "it did nothing the first time"
        assert await self.rows(async_db_session) == once
