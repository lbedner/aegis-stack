"""The tests of a service's reads and reruns earn their keep: one that works
passes all of them, and one broken in any of the ways these break fails."""

from datetime import datetime
from typing import Any, ClassVar

import pytest
from sqlalchemy import update
from sqlalchemy.orm import registry
from sqlmodel import Field, SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

from tests._services import Finds, Reruns
from tests._session import in_turn


class Own(SQLModel, registry=registry()):
    """Tables of these tests' own: not the app's, which have an owner and a
    migration each."""


class Line(Own, table=True):
    id: int | None = Field(default=None, primary_key=True)
    place: int
    count: int = 1
    deleted_at: datetime | None = None


class Lines(Finds):
    broken: ClassVar[str] = ""

    async def put(self, db: AsyncSession, place: Any) -> Line:
        line = Line(place=place)
        db.add(line)
        await db.flush()
        return line

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        if self.broken == "finds nothing":
            return []
        lines = select(Line.id)
        if self.broken != "finds everyone's":
            lines = lines.where(Line.place == place)
        if self.broken != "finds a deleted one":
            lines = lines.where(Line.deleted_at.is_(None))
        return list((await db.exec(lines)).all())


class OneLine(Lines):
    """The same, asked for by its id."""

    async def find(self, db: AsyncSession, place: Any, row: Any) -> list[int]:
        return [n for n in await super().find(db, place, row) if n == row.id]


class Count(Reruns):
    """Sets its line's count, behind the back of the session that holds it."""

    writes = (Line,)
    broken: ClassVar[str] = ""

    async def given(self, db: AsyncSession) -> None:
        self.held = await Lines().put(db, 1)

    async def run(self, db: AsyncSession) -> None:
        if self.broken == "does nothing":
            return
        if self.broken == "adds it again":
            await Lines().put(db, 1)
        count = Line.count + 1 if self.broken == "counts it again" else 2
        counted = update(Line).values(count=count)
        await db.exec(counted, execution_options={"synchronize_session": False})


PLACED = "test_it_finds_what_is_there_and_nothing_from_elsewhere"
DELETED = "test_a_deleted_one_is_not_found"
AGAIN = "test_run_again_it_changes_nothing"


@pytest.fixture
async def db(async_db_session: AsyncSession) -> AsyncSession:
    connection = await async_db_session.connection()
    await connection.run_sync(Line.metadata.create_all)
    return async_db_session


@in_turn
@pytest.mark.parametrize(
    ("facts", "test"),
    [
        (Lines, PLACED),
        (Lines, DELETED),
        (OneLine, PLACED),
        (OneLine, DELETED),
        (Count, AGAIN),
    ],
)
async def test_what_works_passes(facts: type[Any], test: str, db: AsyncSession) -> None:
    await getattr(facts(), test)(db)


@in_turn
@pytest.mark.parametrize(
    ("broken", "facts", "test"),
    [
        ("finds nothing", Lines, PLACED),
        ("finds everyone's", Lines, PLACED),
        ("finds nothing", Lines, DELETED),
        ("finds a deleted one", Lines, DELETED),
        ("finds nothing", OneLine, PLACED),
        ("finds everyone's", OneLine, PLACED),
        ("finds a deleted one", OneLine, DELETED),
        ("does nothing", Count, AGAIN),
        ("adds it again", Count, AGAIN),
        ("counts it again", Count, AGAIN),
    ],
)
async def test_what_is_broken_this_way_is_caught(
    broken: str,
    facts: type[Any],
    test: str,
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(facts, "broken", broken)

    with pytest.raises(AssertionError):
        await getattr(facts(), test)(db)
