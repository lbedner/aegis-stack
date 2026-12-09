"""Seed rows: put in what is missing by key, never touch what is there.

Everything seeded is editable afterwards, so a row whose key is already
present is left alone. One query finds what is present; the rest is added.
Each seeded table is registered (``SEEDED``), so a revision that makes one
seeds it too: ``op.create_table`` fires no ``after_create``.
"""

from collections.abc import Callable
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, Table, event

# Each seeded table's seeder, by table name, in the order the models
# registered them (a table pointing at another's rows comes after it).
SEEDED: dict[str, Callable[[Connection], None]] = {}


def seeded_on_create(table: Table, rows: Callable[[], list[dict[str, Any]]]) -> None:
    """Seed a table of rows by ``key`` whose text is the app's to start
    with (a prompt, a line): on a connection, each of ``rows()`` whose key
    has no row yet goes in. It runs when the table is made (``create_all``,
    or the revision that makes it, through ``SEEDED``), never at boot: a
    row removed would come back. It writes only the rows' own columns, fixed:
    a migration seeding through the model would write a column a later
    revision adds, before that revision runs."""

    def seed(connection: Connection) -> None:
        wanted = rows()
        fixed = sa.table(table.name, *(sa.column(name) for name in wanted[0]))
        held = set(connection.execute(sa.select(fixed.c.key)).scalars())
        if missing := [row for row in wanted if row["key"] not in held]:
            connection.execute(fixed.insert(), missing)

    event.listen(table, "after_create", lambda _t, connection, **_kw: seed(connection))
    SEEDED[table.name] = seed
