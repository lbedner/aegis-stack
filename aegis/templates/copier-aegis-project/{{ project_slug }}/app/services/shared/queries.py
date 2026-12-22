"""Statement fragments more than one service builds its WHERE out of."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from app.core.time import as_stored

if TYPE_CHECKING:
    from sqlmodel.ext.asyncio.session import AsyncSession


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
