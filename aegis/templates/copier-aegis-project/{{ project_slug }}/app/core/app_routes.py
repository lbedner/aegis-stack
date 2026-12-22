"""The API routes an app serves, for everything that reads them (Overseer's
route list and patterns, the load tests).

FastAPI keeps an included router as one entry of ``app.routes``, so a loop
over that misses every route inside it. ``api_routes`` opens them up, each
route as the app serves it: its full path, and the dependencies and tags its
router was included with.
"""

from collections.abc import Iterable
from typing import cast

from fastapi.routing import APIRoute, iter_route_contexts
from starlette.routing import BaseRoute
from starlette.types import Scope


def api_routes(routes: Iterable[BaseRoute]) -> list[APIRoute]:
    """Every API route in ``routes``, those of included routers with them.
    Each reads like an ``APIRoute`` and is not one by ``isinstance``."""
    return [
        cast(APIRoute, route)
        for route in iter_route_contexts(list(routes))
        if isinstance(route.original_route, APIRoute)
    ]


def served_path(scope: Scope) -> str | None:
    """The full path (``/api/v1/users/{id}``) of the route that took the
    request, or None when none did. ``scope["route"]`` is the route as its
    own router wrote it; the path it is served at is in FastAPI's entry."""
    served = scope.get("fastapi", {}).get("effective_route_context")
    route = getattr(served, "starlette_route", None) or served or scope.get("route")
    return getattr(route, "path", None)
