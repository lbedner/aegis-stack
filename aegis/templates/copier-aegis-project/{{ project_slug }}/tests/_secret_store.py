"""The secrets component's own store, for the tests that run it for real."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from sqlmodel import select

from app.components.secrets import store as store_module
from app.components.secrets.models import SecretRecord
from app.core import encryption, secrets
from app.core.cache import get_cache
from app.core.config import settings
from app.core.db import get_async_session
from app.core.secrets import Secret

KEY = "sk-live-0123456789abcdWXYZ"
DECLARED = (
    Secret("TEST_API_KEY", owner="Test"),
    Secret("TEST_FROM_EMAIL", owner="Test", secret=False),
)


@asynccontextmanager
async def installed(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    """The store, holding ``DECLARED``; what it was given is gone after."""
    monkeypatch.setitem(
        settings.__dict__, "ENCRYPTION_KEY", "test-encryption-key-0123456789"
    )
    encryption._reset_cache()
    monkeypatch.setattr(secrets, "declared", lambda: DECLARED)
    secrets.set_store(None)
    assert store_module.install() is None
    yield
    secrets.set_store(None)
    async with get_async_session() as db:
        for row in (await db.exec(select(SecretRecord))).all():
            await db.delete(row)
        await db.commit()
    await get_cache().invalidate_prefix(store_module.CACHE_PREFIX)
    encryption._reset_cache()
