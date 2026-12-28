"""``live``: a query for a table's rows that are there and are one owner's.
What it finds is held on a table of these tests' own; that every table that
keeps its deleted rows is one it knows, on the app's."""

from collections.abc import Collection
from typing import Any

import pytest
from queryspy import assert_max_queries
from sqlalchemy.orm import aliased
from sqlmodel import Field, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.soft_deletes import SoftDeletes
from app.core.time import utcnow
from app.services.shared.queries import live, live_filters, live_row
from app.services.system import query_patterns
from tests._services import Finds
from tests._session import Own, make_own_tables

TABLES = {m.class_.__name__: m.class_ for m in SQLModel._sa_registry.mappers}
KEPT = {n: t for n, t in TABLES.items() if "deleted_at" in t.model_fields}


class Note(Own, SoftDeletes, table=True):
    id: int | None = Field(default=None, primary_key=True)
    owner_user_id: int


class Page(Own, table=True):
    """Nobody's, and gone once deleted."""

    id: int | None = Field(default=None, primary_key=True)


@pytest.fixture(autouse=True)
async def _tables(async_db_session: AsyncSession) -> None:
    await make_own_tables(async_db_session)


class TestLive(Finds):
    async def put(self, db: AsyncSession, place: Any) -> Note:
        note = Note(owner_user_id=place)
        db.add(note)
        await db.flush()
        return note

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        return [note.id or 0 for note in (await db.exec(live(Note, place))).all()]


class TestLiveFilters(TestLive):
    """The same rows, where a query wants a column of them, by an alias."""

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        other = aliased(Note)
        ids = select(other.id).where(*live_filters(other, place))
        return [i or 0 for i in (await db.exec(ids)).all()]


async def test_no_owner_is_everyone_and_the_deleted_are_there_when_asked_for(
    async_db_session: AsyncSession,
) -> None:
    db = async_db_session
    db.add_all(Note(id=n, owner_user_id=n) for n in (1, 2))
    db.add(Note(id=3, owner_user_id=1, deleted_at=utcnow()))
    await db.flush()

    everyones = (await db.exec(live(Note, None).order_by(Note.id))).all()
    with_deleted = live(Note, 1, with_deleted=True).order_by(Note.id)

    assert [n.id for n in everyones] == [1, 2]
    assert [n.id for n in (await db.exec(with_deleted)).all()] == [1, 3]


class TestLiveRow(TestLive):
    """The one row, by its id; asked for again, without a query."""

    async def find(self, db: AsyncSession, place: Any, row: Any) -> Collection[int]:
        found = await live_row(db, Note, row.id, place)
        with assert_max_queries(0):
            assert await live_row(db, Note, row.id, place) is found
        return [] if found is None else [found.id or 0]


def test_a_table_that_is_nobodys_has_no_owner_to_ask_for() -> None:
    """Not every row of it, as if the owner had been checked."""
    assert live_filters(Page, None) == []
    with pytest.raises(AttributeError):
        live(Page, 1)


def test_the_query_pattern_reads_the_same_ones_from_the_source() -> None:
    assert query_patterns.tables() == set(KEPT)


@pytest.mark.parametrize("name", sorted(KEPT))
def test_every_table_that_keeps_its_deleted_rows_is_one_live_knows(name: str) -> None:
    table = KEPT[name]
    owner = 1 if "owner_user_id" in table.model_fields else None

    where = str(live(table, owner).whereclause)

    assert "deleted_at IS NULL" in where
    assert ("owner_user_id = " in where) == (owner is not None)
