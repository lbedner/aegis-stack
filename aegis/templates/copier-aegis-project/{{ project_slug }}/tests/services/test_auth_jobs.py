"""The auth service's scheduled jobs."""

from datetime import timedelta
from typing import Any

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.core.time import utcnow
from app.models.refresh_token import RefreshToken
from app.services.auth import jobs
from app.services.auth.service import REFRESH_TOKEN_RETENTION_DAYS
from tests._session import opens, rows_of


async def test_the_cleanup_deletes_tokens_past_their_grace_on_an_async_session(
    async_db_session: AsyncSession, user_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a blocking session it waited for the write lock with the worker's
    loop stopped, so an async session holding the lock on that loop could
    not commit and let go: the worker hung for the 30 s timeout, then
    this failed."""
    monkeypatch.setattr(jobs, "get_async_session", opens(async_db_session))
    user = await user_factory()
    for token, days in (("gone", REFRESH_TOKEN_RETENTION_DAYS + 1), ("kept", 1)):
        async_db_session.add(
            RefreshToken(
                token=token,
                user_id=user.id,
                family_id=token,
                expires_at=utcnow() - timedelta(days=days),
            )
        )
    await async_db_session.commit()

    await jobs.cleanup_expired_refresh_tokens_job()

    left = await rows_of(async_db_session, RefreshToken)
    assert [row.token for row in left] == ["kept"]
