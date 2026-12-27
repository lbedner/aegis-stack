"""The one way a test hands the app's session openers its own session, and
reads back what landed in it, and flushes a row in a process of its own; and
the home of a test's own tables."""

from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager
import subprocess
import sys
from typing import Any

import pytest
from sqlalchemy import Engine, event
from sqlalchemy.orm import registry
from sqlmodel import SQLModel, select
from sqlmodel.ext.asyncio.session import AsyncSession

# A test that asks in a loop, so the same reads repeat; two requests in turn are
# not one. Said of each test, not its class: what is added to the class is held
# to the gate.
in_turn = pytest.mark.queryspy(allow_n_plus_one=True)


class Own(SQLModel, registry=registry()):
    """Tables of a test's own: not the app's, which have an owner and a
    migration each."""


async def make_own_tables(db: AsyncSession) -> None:
    await (await db.connection()).run_sync(Own.metadata.create_all)


def opens(
    session: AsyncSession,
) -> Callable[..., AbstractAsyncContextManager[AsyncSession]]:
    """A stand-in for ``get_async_session`` that yields ``session``, as a
    reader or a writer: ``monkeypatch.setattr(module, "get_async_session",
    opens(session))``."""

    @asynccontextmanager
    async def opener(read_only: bool = False) -> AsyncIterator[AsyncSession]:
        yield session

    return opener


@contextmanager
def statements(containing: str = "") -> Iterator[list[str]]:
    """The SQL run inside the block, in order, of what has ``containing`` in
    it: counted at the cursor, so no cache of the ORM's hides a round trip."""
    ran: list[str] = []

    def keep(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if containing in statement:
            ran.append(statement)

    event.listen(Engine, "before_cursor_execute", keep)
    try:
        yield ran
    finally:
        event.remove(Engine, "before_cursor_execute", keep)


async def rows_of(db: AsyncSession, model: Any) -> list[Any]:
    """Every row of ``model`` the session can see, as the database has it."""
    # Or a row the test still holds is handed back as it was.
    fresh = select(model).execution_options(populate_existing=True)
    return list((await db.exec(fresh)).all())


def flushes_alone(
    module: str, model: str, **fields: Any
) -> subprocess.CompletedProcess[str]:
    """Flush one ``model`` row in a fresh interpreter that imported only
    ``module`` and the app's database layer, the way a CLI command or a
    worker does. The suite imports every model, so a foreign key to a
    table nothing else loaded shows up only here."""
    code = (
        "import app.core.db\n"
        "from sqlalchemy import create_engine\n"
        "from sqlmodel import Session\n"
        f"from {module} import {model}\n"
        f"row = {model}(**{fields!r})\n"
        "engine = create_engine('sqlite://')\n"
        f"{model}.__table__.create(engine)\n"
        "with Session(engine) as session:\n"
        "    session.add(row)\n"
        "    session.flush()\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
