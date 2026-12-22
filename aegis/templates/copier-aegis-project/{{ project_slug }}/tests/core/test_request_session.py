"""A request's session ends when its handler returns, before the response is
sent: a stream then holds no connection while it is open, and what a write
answers with is already committed when the caller reads it back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
import pytest

# Skip before touching SQLAlchemy: a stack without a database ships neither.
db_module = pytest.importorskip("app.core.db", reason="no database in this stack")

from sqlalchemy import text  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402


def test_a_stream_holds_no_session_while_it_is_sent() -> None:
    app = FastAPI()

    @app.get("/stream")
    async def stream(
        session: AsyncSession = Depends(db_module.get_async_db),
    ) -> StreamingResponse:
        await session.exec(text("SELECT 1"))  # type: ignore[call-overload]
        held = [session.in_transaction()]

        async def body() -> AsyncIterator[str]:
            held.append(session.in_transaction())
            yield repr(held)

        return StreamingResponse(body())

    with TestClient(app) as client:
        assert client.get("/stream").text == "[True, False]"


def test_every_dependency_of_a_request_shares_its_session() -> None:
    app = FastAPI()

    async def nested(session: AsyncSession = Depends(db_module.get_async_db)) -> int:
        return id(session)

    @app.get("/one")
    async def one(
        other: int = Depends(nested),
        session: AsyncSession = Depends(db_module.get_async_db),
    ) -> bool:
        return other == id(session)

    with TestClient(app) as client:
        assert client.get("/one").json() is True
