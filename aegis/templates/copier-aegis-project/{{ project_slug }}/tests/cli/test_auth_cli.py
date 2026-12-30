"""``auth``: real accounts, made and promoted by whoever has the server's
shell. A password is asked (hidden, twice), never an option and never
printed, but for a test user's."""

import pytest
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cli import auth as auth_cli
from app.core.config import settings
from app.core.security import verify_password
from app.models.user import User
from app.services.auth.deps import is_admin
from app.services.auth.service import UserService
from tests._audit import has_roles
from tests._cli import said
from tests._session import opens

PASSWORD = "a-long-passphrase"
ME = "me@example.org"

# Accounts made in turn, each looked up first.
pytestmark = pytest.mark.queryspy(allow_n_plus_one=True)


@pytest.fixture
def users(
    monkeypatch: pytest.MonkeyPatch, async_db_session: AsyncSession
) -> UserService:
    monkeypatch.setattr(auth_cli, "get_async_session", opens(async_db_session))
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [ME])
    return UserService(async_db_session)


async def _create(
    email: str, password: str = PASSWORD, *args: str, code: int = 0
) -> str:
    """``auth create-user``, the password typed twice."""
    command = ("auth", "create-user", "--email", email, *args)
    return await said(*command, input=f"{password}\n{password}\n", code=code)


async def test_create_user_asks_the_password_twice_and_never_prints_it(
    users: UserService,
) -> None:
    out = await _create(ME, PASSWORD, "--full-name", "Me")
    user = await users.get_user_by_email(ME)
    assert user is not None
    assert verify_password(PASSWORD, user.hashed_password)
    assert user.is_verified and user.full_name == "Me"
    assert ME in out and PASSWORD not in out
    assert "ADMIN_USER_EMAILS" not in out  # already an admin

    assert "already exists" in await _create(ME, code=1)


async def test_create_user_says_how_to_make_it_an_admin(users: UserService) -> None:
    assert "ADMIN_USER_EMAILS" in await _create("other@example.org")


async def test_create_user_refuses_a_short_password(users: UserService) -> None:
    await _create(ME, "short", code=1)
    assert await users.get_user_by_email(ME) is None


async def test_a_test_users_taken_email_is_said_once(users: UserService) -> None:
    await _create(ME)
    out = await said("auth", "create-test-user", "--email", ME, code=1)
    assert "already exists" in out
    assert len(out.strip().splitlines()) == 1


async def test_test_users_take_the_next_free_addresses(users: UserService) -> None:
    """One, then several: each numbered after those there are, on the
    password that is printed; and all of them listed."""
    asked = ("--prefix", "qa", "--domain", "example.org")
    await said("auth", "create-test-user", *asked, "--password", PASSWORD)
    more = await said("auth", "create-test-users", *asked, "--count", "2")

    made = {user.email: user for user in await users.list_users()}
    assert {"qa@example.org", "qa1@example.org", "qa2@example.org"} <= set(made)
    assert verify_password(PASSWORD, made["qa@example.org"].hashed_password)
    assert any(
        verify_password(word, made["qa2@example.org"].hashed_password)
        for word in more.split()
    )
    everyone = await said("auth", "list-users")
    assert all(email in everyone for email in made)

    await said("auth", "create-test-users", *asked, "--count", "0", code=1)


@pytest.fixture
async def signed_up(users: UserService, user_factory) -> User:
    """Someone who signed up on the site with the address on the list."""
    return await user_factory(email=ME)


async def test_promote_user_makes_whoever_signed_up_the_admin(signed_up: User) -> None:
    """Whoever has the server's shell vouches for them: no email is sent. It
    says whose password goes on working."""
    assert not is_admin(signed_up)
    out = await said("auth", "promote-user", "--email", ME)
    assert is_admin(signed_up) and signed_up.is_verified
    assert "keeps their password" in out


async def test_promote_user_refuses_an_address_nobody_has(users: UserService) -> None:
    ghost = "ghost@example.org"
    assert ghost in await said("auth", "promote-user", "--email", ghost, code=1)


@pytest.mark.skipif(has_roles(), reason="the role makes them one")
async def test_promote_user_says_when_the_list_lacks_them(
    signed_up: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [])
    out = await said("auth", "promote-user", "--email", ME)
    assert "ADMIN_USER_EMAILS" in out


@pytest.mark.skipif(not has_roles(), reason="no roles to give")
@pytest.mark.parametrize(
    ("role", "code", "left"), [("moderator", 0, "moderator"), ("king", 1, "user")]
)
async def test_a_lesser_role_vouches_for_nobody(
    signed_up: User, role: str, code: int, left: str
) -> None:
    await said("auth", "promote-user", "--email", ME, "--role", role, code=code)
    assert getattr(signed_up, "role") == left  # noqa: B009 - no such column on basic auth
    assert not signed_up.is_verified
