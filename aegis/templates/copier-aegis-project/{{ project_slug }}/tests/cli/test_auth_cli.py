"""``auth create-user``: a real account, its password asked (hidden, twice),
never an option and never printed."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.cli import auth as auth_cli
from app.core.config import settings
from app.models.user import User, UserCreate
from app.services.auth.deps import is_admin
from tests._audit import has_roles
from tests._cli import invoke

PASSWORD = "a-long-passphrase"


class Users:
    """The ``UserService`` the command uses, holding what it creates."""

    made: dict[str, Any]

    def __init__(self, session: Any) -> None:
        pass

    async def get_user_by_email(self, email: str) -> Any:
        return self.made.get(email)

    async def create_user(self, data: UserCreate) -> Any:
        self.made[data.email] = data
        # The real model: a stand-in lacks fields a stack adds (``role``).
        self.user = User(id=1, email=data.email, hashed_password="!")
        return self.user

    async def update_user(self, user_id: int, **said: Any) -> Any:
        return self.user.sqlmodel_update(said)


@pytest.fixture
def made(monkeypatch: pytest.MonkeyPatch) -> dict[str, UserCreate]:
    @asynccontextmanager
    async def session() -> AsyncIterator[None]:
        yield None

    Users.made = {}
    monkeypatch.setattr(auth_cli, "UserService", Users)
    monkeypatch.setattr(auth_cli, "get_async_session", session)
    monkeypatch.setattr(settings, "AUTH_ENABLED", True)
    monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", ["me@example.com"])
    return Users.made


def test_create_user_asks_the_password_twice_and_never_prints_it(
    made: dict[str, UserCreate],
) -> None:
    result = invoke(
        ["auth", "create-user", "--email", "me@example.com"],
        input=f"{PASSWORD}\n{PASSWORD}\n",
    )
    assert result.exit_code == 0, result.output
    assert made["me@example.com"].password == PASSWORD
    assert PASSWORD not in result.output
    assert "me@example.com" in result.output
    assert "ADMIN_USER_EMAILS" not in result.output  # already an admin


def test_create_user_says_how_to_make_it_an_admin(
    made: dict[str, UserCreate],
) -> None:
    result = invoke(
        ["auth", "create-user", "--email", "other@example.com"],
        input=f"{PASSWORD}\n{PASSWORD}\n",
    )
    assert result.exit_code == 0, result.output
    assert "ADMIN_USER_EMAILS" in result.output


@pytest.fixture
def signed_up(made: dict[str, UserCreate], monkeypatch: pytest.MonkeyPatch) -> User:
    """Someone who signed up on the site with the address on the list."""
    account = User(id=1, email="me@example.com", hashed_password="!")
    monkeypatch.setattr(Users, "user", account, raising=False)
    monkeypatch.setitem(Users.made, account.email, account)
    return account


def test_promote_user_makes_whoever_signed_up_the_admin(signed_up: User) -> None:
    """Whoever has the server's shell vouches for them: no email is sent. It
    says whose password goes on working."""
    assert not is_admin(signed_up)

    result = invoke(["auth", "promote-user", "--email", signed_up.email])

    assert result.exit_code == 0, result.output
    assert is_admin(signed_up) and signed_up.is_verified
    assert "keeps their password" in result.output


@pytest.mark.skipif(has_roles(), reason="the role makes them one")
def test_promote_user_says_when_the_list_lacks_them(
    signed_up: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ADMIN_USER_EMAILS", [])

    result = invoke(["auth", "promote-user", "--email", signed_up.email])

    assert "ADMIN_USER_EMAILS" in result.output


@pytest.mark.skipif(not has_roles(), reason="no roles to give")
def test_a_lesser_role_vouches_for_nobody(signed_up: User) -> None:
    asked = ["auth", "promote-user", "--email", signed_up.email, "--role", "user"]

    assert invoke(asked).exit_code == 0
    assert not signed_up.is_verified


def test_create_user_refuses_an_email_already_taken(
    made: dict[str, UserCreate],
) -> None:
    made["me@example.com"] = UserCreate(email="me@example.com", password=PASSWORD)
    result = invoke(
        ["auth", "create-user", "--email", "me@example.com"],
        input=f"{PASSWORD}\n{PASSWORD}\n",
    )
    assert result.exit_code == 1
    assert "already exists" in result.output


def test_a_test_users_taken_email_is_said_once(made: dict[str, UserCreate]) -> None:
    made["me@example.com"] = UserCreate(email="me@example.com", password=PASSWORD)
    result = invoke(["auth", "create-test-user", "--email", "me@example.com"])
    assert result.exit_code == 1
    assert "already exists" in result.output
    assert len(result.output.strip().splitlines()) == 1


def test_create_user_refuses_a_short_password(made: dict[str, UserCreate]) -> None:
    result = invoke(
        ["auth", "create-user", "--email", "me@example.com"], input="short\nshort\n"
    )
    assert result.exit_code == 1
    assert not made
