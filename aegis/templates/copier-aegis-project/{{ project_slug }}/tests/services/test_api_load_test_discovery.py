"""The routes of an app a load test can be aimed at, and which need auth.

Auth is found by the dependency the caller names, so discovery knows
nothing of the project's auth service.
"""

from typing import Any

from fastapi import Depends, FastAPI

from app.services.load_test.api.discovery import list_routes


async def _auth_dep() -> dict[str, int]:
    return {"user_id": 1}


async def _answer() -> dict[str, Any]:
    return {}


async def _answer_by_two_ids(item_id: str, user_id: str) -> dict[str, Any]:
    return {}


def _build_app() -> FastAPI:
    app = FastAPI()
    signed_in = [Depends(_auth_dep)]
    app.get("/health", tags=["system"])(_answer)
    app.get("/api/users", tags=["users"], dependencies=signed_in)(_answer)
    app.post("/api/users", tags=["users"], dependencies=signed_in)(_answer)
    app.post("/api/login")(_answer)
    app.get("/api/items/{item_id}/owner/{user_id}")(_answer_by_two_ids)
    # A person's pages answer a session cookie, never the bearer token a run
    # sends.
    app.get("/overseer/components/{name}")(_answer)
    app.post("/partials/overseer/server/load-tests")(_answer)
    return app


def test_every_route_is_listed_with_what_a_run_must_give_it() -> None:
    """Not HEAD, OPTIONS, the docs pages or Overseer's own."""
    routes = list_routes(_build_app(), auth_dependency=_auth_dep)

    assert [
        (r.method, r.path, r.requires_auth, r.tags, r.path_params) for r in routes
    ] == [
        ("GET", "/health", False, ["system"], []),
        ("GET", "/api/users", True, ["users"], []),
        ("POST", "/api/users", True, ["users"], []),
        ("POST", "/api/login", False, [], []),
        (
            "GET",
            "/api/items/{item_id}/owner/{user_id}",
            False,
            [],
            ["item_id", "user_id"],
        ),
    ]


def test_with_no_auth_named_no_route_needs_it() -> None:
    assert not any(route.requires_auth for route in list_routes(_build_app()))
