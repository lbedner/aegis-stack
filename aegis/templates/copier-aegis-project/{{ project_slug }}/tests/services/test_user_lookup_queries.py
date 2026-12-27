"""``get_user_by_id`` is a primary-key lookup, so it must go through the
session's identity map rather than issuing a fresh SELECT every call.

Every write path in ``UserService`` re-reads the user first - update,
deactivate, verify, reset - so a single request routinely asks the
database for the same row two or three times.
"""

from __future__ import annotations

from queryspy import assert_max_queries
from sqlmodel.ext.asyncio.session import AsyncSession

from app.services.auth.domains.users.accounts import UserService


class TestUserByIdUsesTheIdentityMap:
    async def test_second_lookup_issues_no_sql(
        self, async_db_session: AsyncSession, user_factory
    ) -> None:
        created = await user_factory()
        service = UserService(async_db_session)

        first = await service.get_user_by_id(created.id)
        assert first is not None

        with assert_max_queries(0):
            again = await service.get_user_by_id(created.id)
        assert again is not None and again.id == created.id


class TestUsersByIds:
    async def test_many_users_in_one_query(
        self, async_db_session: AsyncSession, user_factory
    ) -> None:
        """A table of spenders names every row: one IN query, never a
        lookup per row; deleted and unknown ids are simply absent."""
        kept = await user_factory()
        other = await user_factory()
        gone = await user_factory()
        service = UserService(async_db_session)
        await service.delete_user(gone.id)
        await async_db_session.connection()  # the fixture's savepoint, not counted

        with assert_max_queries(1):
            unknown = max(kept.id, other.id, gone.id) + 1_000
            found = await service.get_users_by_ids(
                [kept.id, other.id, gone.id, unknown]
            )
        assert set(found) == {kept.id, other.id}
        assert found[kept.id].email == kept.email
