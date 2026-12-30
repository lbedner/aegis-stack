"""Statement fragments more than one service builds its WHERE out of."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, TypeVar

from app.core.time import as_stored

if TYPE_CHECKING:
    from sqlmodel.ext.asyncio.session import AsyncSession
    from sqlmodel.sql.expression import SelectOfScalar

Row = TypeVar("Row")


def day_of(value: date | str) -> str:
    """A ``func.date(...)`` column's value as ``YYYY-MM-DD``: a ``date`` on
    PostgreSQL, already a string on SQLite."""
    return value if isinstance(value, str) else value.isoformat()


def within(column: Any, start: Any | None, end: Any | None) -> list[Any]:
    """Clauses keeping ``column`` in ``[start, end)``, for ``.where(*...)``:
    a row at ``end`` is the next window's, so adjacent windows never count
    it twice. An open end (``None``) is no bound. A datetime bound is taken
    to the columns' clock (naive UTC), which Postgres insists on."""
    start, end = (as_stored(b) if isinstance(b, datetime) else b for b in (start, end))
    clauses = []
    if start is not None:
        clauses.append(column >= start)
    if end is not None:
        clauses.append(column < end)
    return clauses


def owner_clause(column: Any, owner_user_id: int | None) -> Any:
    """Match one owner's rows; a NULL owner is the standalone (no auth)
    install, so ``owner_user_id=None`` means ``IS NULL``, not "no filter"."""
    return column.is_(None) if owner_user_id is None else column == owner_user_id


def owner_filters(column: Any, owner_user_id: int | None) -> list[Any]:
    """Clauses scoping ``column`` to one owner, for ``.where(*...)``.

    Unlike ``owner_clause``, ``None`` means "no filter": a standalone
    install reads every row.
    """
    return [] if owner_user_id is None else [column == owner_user_id]


def stored_owner(owner_user_id: int | None) -> int:
    """The owner a NOT NULL owner column stores: ``0`` for a standalone
    (no auth) install, else the user."""
    return 0 if owner_user_id is None else owner_user_id


def visible_to(column: Any, owner_user_id: int | None) -> list[Any]:
    """Clauses for a table whose NULL-owner rows are shared seeds: the
    seeds plus this owner's rows, for ``.where(*...)``.

    ``None`` is a standalone install, which sees every row.
    """
    if owner_user_id is None:
        return []
    return [column.is_(None) | (column == owner_user_id)]


def is_visible_to(row: Any, owner_user_id: int | None) -> bool:
    """``visible_to``, of a row already read."""
    return owner_user_id is None or row.owner_user_id in (None, owner_user_id)


def live_filters(
    model: Any, owner_user_id: int | None, *, with_deleted: bool = False
) -> list[Any]:
    """Clauses keeping ``model``'s rows that are ``owner_user_id``'s
    (``None`` is everyone's, and all there is to ask of a table that is
    nobody's) and not deleted, for ``.where(*...)``: a column or a total of
    it, or a table joined to. A whole row starts from ``live``. Where rows
    with no owner are shared, pass ``None`` and add ``visible_to``."""
    # Here, not at the top: a stack without a database has this module too.
    from sqlalchemy import inspect

    from app.core.soft_deletes import SoftDeletes

    clauses = [] if owner_user_id is None else [model.owner_user_id == owner_user_id]
    if not with_deleted and issubclass(inspect(model).mapper.class_, SoftDeletes):
        clauses.append(model.deleted_at.is_(None))
    return clauses


def live(
    model: type[Row], owner_user_id: int | None, *, with_deleted: bool = False
) -> SelectOfScalar[Row]:
    """A select of ``model``'s rows that are there and are
    ``owner_user_id``'s (``live_filters``), to narrow:
    ``live(Document, owner_user_id).where(Document.id == 3)``."""
    from sqlmodel import select

    filters = live_filters(model, owner_user_id, with_deleted=with_deleted)
    return select(model).where(*filters)


async def live_row(
    db: AsyncSession,
    model: type[Row],
    row_id: int,
    owner_user_id: int | None,
    *,
    with_deleted: bool = False,
) -> Row | None:
    """The one row of ``live`` with this id. By ``get``, so one the session
    already holds is not asked for again."""
    row: Any = await db.get(model, row_id)
    if row is None:
        return None
    if not with_deleted and getattr(row, "deleted_at", None) is not None:
        return None
    return row if owner_user_id is None or row.owner_user_id == owner_user_id else None


async def set_where(
    db: AsyncSession, model: Any, row_id: int, *where: Any, **values: Any
) -> bool:
    """Set ``values`` on one row only while ``where`` holds, in one statement:
    whether it did. The caller commits."""
    from sqlalchemy import update

    done: Any = await db.execute(
        update(model).where(model.id == row_id, *where).values(**values)
    )
    return done.rowcount == 1


# Rows per statement: far under the ~32k bind parameters Postgres and
# SQLite allow, at fifteen parameters a row.
BATCH = 1_000


def chunks(rows: Sequence[Any]) -> Iterator[Sequence[Any]]:
    """``rows``, ``BATCH`` at a time."""
    for start in range(0, len(rows), BATCH):
        yield rows[start : start + BATCH]


def upsert(
    db: "AsyncSession", model: Any, rows: Sequence[dict[str, Any]], keys: list[str]
) -> Any:
    """Insert ``rows``, each with the same columns; one whose ``keys`` exist
    takes every other value."""
    # Here, not at the top: a stack without a database has this module too.
    from app.core.db import insert

    statement = insert(db, model).values(list(rows))
    return statement.on_conflict_do_update(
        index_elements=keys,
        set_={name: statement.excluded[name] for name in rows[0] if name not in keys},
    )
