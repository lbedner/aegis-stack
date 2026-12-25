"""The route pattern: every endpoint the API publishes, read from the
running app. What a route's handler reaches is ``dry_path``'s; the tests
of one that creates something, ``testing_patterns``'s."""

from collections.abc import Iterable

from fastapi.routing import APIRoute
from starlette.responses import StreamingResponse
from starlette.routing import BaseRoute

from app.core.app_routes import api_routes
from app.core.route_auth import route_requires_auth

from .dry_path import entry_of, hands_off, reaches_service
from .pattern_findings import defined_at
from .patterns import (
    API_PACKAGE,
    THIN_STATEMENTS,
    Pattern,
    Rule,
    Step,
    from_services,
    label,
    returns,
    statement_count,
    thin,
)
from .testing_patterns import created_at


def dependency_names(route: APIRoute) -> set[str]:
    """Every dependency the route pulls in, however deeply nested."""
    names: set[str] = set()
    pending = list(route.dependant.dependencies)
    while pending:
        dependant = pending.pop()
        names.add(getattr(dependant.call, "__name__", ""))
        pending.extend(dependant.dependencies)
    return names


def _streams(route: APIRoute) -> bool:
    """True when the route answers with a stream rather than a model."""
    response_class = getattr(route.response_class, "value", route.response_class)
    for candidate in (response_class, returns(route.endpoint)):
        if isinstance(candidate, type) and issubclass(candidate, StreamingResponse):
            return True
    return False


def _untyped_ok(route: APIRoute) -> bool:
    """No body to type: 204 No Content, or a stream."""
    return route.status_code == 204 or _streams(route)


def _injects_service(route: APIRoute) -> bool:
    """A handler dependency hands it a service (which brings the session)."""
    return any(from_services(returns(d.call)) for d in route.dependant.dependencies)


def _uses_service(route: APIRoute) -> bool:
    """It is handed a service, or its handler's dry path reaches one (a
    dependency living in a service, auth's current user, is not its own)."""
    return _injects_service(route) or reaches_service(
        entry_of(route.endpoint, label(route))
    )


def _thin_route(route: APIRoute) -> bool:
    """Thin when it hands off to a service, or to its component's own module
    outside the API (where that component's CLI shares the work)."""
    hands = _injects_service(route) or hands_off(entry_of(route.endpoint, label(route)))
    return thin(route.endpoint, hands)


def _creates(route: APIRoute) -> bool:
    """A POST that answers 201 Created."""
    return "POST" in (route.methods or ()) and route.status_code == 201


def _has_creates(route: APIRoute) -> bool:
    """Whether a ``Creates`` class is for it."""
    return route.path_format in (created_at() or ())


def routes(source: Iterable[BaseRoute]) -> list[tuple[str, APIRoute]]:
    """The routes the API publishes: everything in the OpenAPI schema, and
    in the API package, which hides none from its rules."""
    return [
        (label(r), r)
        for r in api_routes(source)
        if r.include_in_schema or r.endpoint.__module__.startswith(API_PACKAGE)
    ]


def _route_rank(route: APIRoute) -> tuple[bool, bool, bool, int, int]:
    """Protected, handed a service, taking a path parameter, in the fewest
    statements (shortest path on a tie)."""
    return (
        route_requires_auth(route),
        _injects_service(route),
        "{" in route.path,
        -statement_count(route.endpoint),
        -len(route.path),
    )


ROUTE = Pattern(
    key="route",
    title="Route",
    summary=(
        "An HTTP endpoint in the API package: a tagged router under a versioned "
        "path, the current user injected when protected, a service injected that "
        "brings the session and does the work, and a response model as the contract."
    ),
    steps=(
        Step("Request", "Arrives at /api/v1/..."),
        Step("Router", "Grouped by tag", follows=lambda r: bool(r.tags)),
        Step(
            "Current user", "Injected on protected routes", applies=route_requires_auth
        ),
        Step(
            "Service",
            "Injected with Depends(get_..._service), which brings the session; "
            "the handler only calls it",
            follows=_uses_service,
        ),
        Step(
            "Response model",
            "The typed contract",
            applies=lambda r: not _untyped_ok(r),
            follows=lambda r: r.response_model is not None,
        ),
    ),
    rules=(
        Rule(
            "api-package",
            "Lives in the API package",
            "The OpenAPI schema is the API's contract. Pages and htmx fragments "
            "are defined elsewhere and set include_in_schema=False.",
            lambda r: r.endpoint.__module__.startswith(API_PACKAGE),
            enforced=True,
        ),
        Rule(
            "versioned",
            "Versioned path",
            "Clients pin a version under /api/v1; /health is the one unversioned probe.",
            lambda r: r.path.startswith(("/api/v1/", "/health")),
        ),
        Rule(
            "tagged",
            "Tagged",
            "Tags group the API docs, the Server's route list and this catalog.",
            lambda r: bool(r.tags),
        ),
        Rule(
            "typed",
            "Typed response",
            "A response model is the contract clients generate against. Streams "
            "and 204 No Content have no body to type.",
            lambda r: r.response_model is not None,
            exempt=_untyped_ok,
        ),
        Rule(
            "thin",
            "Thin handler",
            "The handler takes the request apart and hands it to a service (or its "
            "component's own module), so the work lives where routes, the CLI, tasks "
            f"and jobs can all reach it: at most {THIN_STATEMENTS} statements around "
            "that call, or one statement.",
            _thin_route,
        ),
        Rule(
            "has-creates",
            "Has a Creates class",
            "Creates holds the same checks for every route that creates something: "
            "it reads back as sent, a bad body is refused, nobody signed out makes "
            "or lists one, nobody else is shown it. Written by hand, one route's "
            "tests forget what another's remember.",
            _has_creates,
            exempt=lambda r: not _creates(r),
            gate=True,
            evidence=lambda r: [defined_at(r.endpoint)],
            action=(
                "Say its facts in a test class that inherits Creates "
                "(tests/_creates.py), its path this route's, written out with "
                "its parameters' names."
            ),
            asked=lambda: created_at() is not None,
        ),
    ),
    discover=routes,
    function=lambda r: r.endpoint,
    rank=_route_rank,
)
