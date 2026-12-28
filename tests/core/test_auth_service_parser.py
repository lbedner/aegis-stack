"""``auth[level, engine, oauth]``: what each request means, and which are refused."""

import pytest

from aegis.core.auth_service_parser import (
    AuthServiceConfig,
    is_auth_service_with_options,
    parse_auth_service_config,
)

BASIC, RBAC, ORG = (AuthServiceConfig(level=n) for n in ("basic", "rbac", "org"))
RBAC_OAUTH = AuthServiceConfig(level="rbac", oauth=True)
BASIC_OAUTH = AuthServiceConfig(level="basic", oauth=True)
RBAC_OAUTH_SQLITE = AuthServiceConfig(level="rbac", engine="sqlite", oauth=True)


@pytest.mark.parametrize(
    ("asked", "config"),
    [
        ("auth", BASIC),
        ("auth[]", BASIC),
        ("auth[basic]", BASIC),
        ("auth[rbac]", RBAC),
        ("auth[org]", ORG),
        # In any case, with any space around it.
        ("auth[BASIC]", BASIC),
        ("auth[RbAc]", RBAC),
        ("auth[ORG]", ORG),
        ("  auth  ", BASIC),
        ("  auth[rbac]  ", RBAC),
        ("auth[  rbac  ]", RBAC),
        ("auth[\trbac\t]", RBAC),
        # oauth goes with any level and engine, in any order.
        ("auth[oauth]", BASIC_OAUTH),
        ("auth[OAuth]", BASIC_OAUTH),
        ("auth[basic,oauth]", BASIC_OAUTH),
        ("auth[org,oauth]", AuthServiceConfig(level="org", oauth=True)),
        ("auth[rbac,oauth]", RBAC_OAUTH),
        ("auth[oauth,rbac]", RBAC_OAUTH),
        ("auth[ rbac , oauth ]", RBAC_OAUTH),
        (
            "auth[oauth,sqlite]",
            AuthServiceConfig(level="basic", engine="sqlite", oauth=True),
        ),
        (
            "auth[rbac,oauth,postgres]",
            AuthServiceConfig(level="rbac", engine="postgres", oauth=True),
        ),
        ("auth[rbac,oauth,sqlite]", RBAC_OAUTH_SQLITE),
        ("auth[rbac,sqlite,oauth]", RBAC_OAUTH_SQLITE),
        ("auth[oauth,rbac,sqlite]", RBAC_OAUTH_SQLITE),
    ],
)
def test_what_is_asked_for(asked: str, config: AuthServiceConfig) -> None:
    assert parse_auth_service_config(asked) == config


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        # What would have been valid is named.
        ("auth[bogus]", r"'bogus'.*basic.*rbac.*oauth"),
        ("auth[basic, rbac]", "level"),
        ("auth[oauth,oauth]", "Duplicate.*oauth"),
        ("comms[rbac]", "Expected 'auth'"),
        ("authrbac]", "Expected 'auth'"),
        ("auth[rbac", "Malformed brackets"),
    ],
)
def test_what_is_refused(asked: str, why: str) -> None:
    with pytest.raises(ValueError, match=why):
        parse_auth_service_config(asked)


@pytest.mark.parametrize(
    ("asked", "has"),
    [
        # Plain: the level may still be asked for.
        ("auth", False),
        ("  auth  ", False),
        ("ai", False),
        ("auth_test", False),
        ("my_auth", False),
        ("auth[]", True),
        ("auth[rbac]", True),
        ("  auth[rbac]  ", True),
    ],
)
def test_whether_it_names_options(asked: str, has: bool) -> None:
    assert is_auth_service_with_options(asked) is has
