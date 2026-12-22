"""``api_routes`` opens the routers an app included, however deep: the app's
own ``routes`` holds each as one entry, so a reader of it sees none of theirs.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.testclient import TestClient
from starlette.routing import Mount

from app.core.app_routes import api_routes, served_path
from app.core.route_auth import route_uses_dependency


def _gate() -> None: ...


def _app() -> FastAPI:
    inner = APIRouter(prefix="/inner")
    inner.add_api_route("/{item}", lambda item: item, methods=["POST"], name="deep")
    outer = APIRouter(prefix="/outer")
    outer.include_router(inner)
    app = FastAPI(openapi_url=None)
    app.add_api_route("/top", lambda: None)
    app.include_router(outer, prefix="/v1", dependencies=[Depends(_gate)])
    app.mount("/files", FastAPI())
    return app


def test_a_nested_route_is_listed_as_the_app_serves_it() -> None:
    top, deep = api_routes(_app().routes)

    assert (top.path, top.methods) == ("/top", {"GET"})
    assert (deep.path, deep.methods) == ("/v1/outer/inner/{item}", {"POST"})
    assert deep.name == "deep"
    assert list(deep.param_convertors) == ["item"]


def test_a_route_carries_the_dependencies_it_was_included_with() -> None:
    top, deep = api_routes(_app().routes)

    assert route_uses_dependency(deep, _gate)
    assert not route_uses_dependency(top, _gate)


def test_what_is_not_an_api_route_is_left_out() -> None:
    app = _app()

    assert any(isinstance(route, Mount) for route in app.routes)
    assert "/files" not in {route.path for route in api_routes(app.routes)}


def test_a_request_is_known_by_the_full_path_of_its_route() -> None:
    def where(request: Request) -> str | None:
        return served_path(request.scope)

    inner = APIRouter(prefix="/inner")
    inner.add_api_route("/{item}", where)
    app = FastAPI()
    app.include_router(inner, prefix="/v1")
    app.add_api_route("/top/{item}", where)

    with TestClient(app) as client:
        assert client.get("/v1/inner/7").json() == "/v1/inner/{item}"
        assert client.get("/top/7").json() == "/top/{item}"
    assert served_path({"type": "http"}) is None
