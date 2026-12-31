"""The stack on Overseer's map, for its tests: opened up, a Server with Auth
and Secrets inside it, Auth calling the Database (the model) and needing
Stripe's key; one in trouble; and a finding about Auth, for what it should
fix. A test file takes the client it uses by name."""

import asyncio
import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.components.web_frontend import overseer_zoom
from app.core.edges import SERVER
from app.core.ontology import calls
from app.core.ontology.model import EdgeKind
from app.core.replays import Hop, Recording
from app.services.system import service_pieces, ui_runtime
from app.services.system.models import ComponentStatus, ComponentStatusType
from app.services.system.pattern_findings import Finding
from app.services.system.service_pieces import Piece
from tests._fake_runtime import REDIS, FakeRuntime, use_runtime
from tests._ontology import edge_of, model_of, use_model
from tests._replays import kept
from tests.web.dom import one, select, text
from tests.web.overseer import CACHE, sign_in, status_with

AUTH = ComponentStatus(name="auth", message="Ready", metadata={})
INGRESS = ComponentStatus(name="ingress", message="Routing", metadata={})
# Auth opened up: four pieces, and what each imports.
ROUTER = "app.components.backend.api.auth.router"
ROUTES = "app/components/backend/api/auth/router.py"
PIECES = [
    Piece(
        "piece:router",
        "Router",
        "entry",
        (ROUTER,),
        (ROUTES,),
        skips=("piece:queries",),  # the parts rule's finding: drawn red
    ),
    Piece(
        "piece:facade",
        "Facade",
        "facade",
        ("app.services.auth.service",),
        ("app/services/auth/service.py",),
    ),
    Piece(
        "piece:queries",
        "Queries",
        "data",
        ("app.services.auth.queries",),
        ("app/services/auth/queries.py",),
    ),
    Piece(
        "piece:health",
        "Health",
        "probe",
        ("app.services.auth.health",),
        ("app/services/auth/health.py",),
    ),
]
DB = "component:database"
LINES = {
    # Past the facade to data (red); to the Server it lives in (no line);
    # the database, used by every piece: a rail.
    "piece:router": ["piece:facade", "piece:queries", "component:backend", DB],
    "piece:facade": ["piece:queries", DB],
    "piece:queries": ["piece:facade", DB],  # back a lane (amber)
    "piece:health": ["piece:router", DB],  # a probe: no lines
}


@pytest.fixture
def client(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The Cache, running, and Auth."""
    sign_in(app, monkeypatch, status_with(CACHE, services=[AUTH]))
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    return TestClient(app)


@pytest.fixture
def sampled(client: TestClient) -> None:
    """The sampler's first reading of the containers."""
    asyncio.run(ui_runtime.containers("redis"))


def zoomable(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, *more: ComponentStatus
) -> TestClient:
    """A Server with Auth and Secrets inside it (and ``more`` beside it);
    Auth talks to the Database and Stripe, whose key is set unless a test
    says otherwise."""
    server = ComponentStatus(name="backend", message="FastAPI", metadata={})
    database = ComponentStatus(name="database", message="Connected", metadata={})
    keys = ComponentStatus(name="secrets", message="Stored", metadata={})
    found = status_with(server, database, keys, *more, services=[AUTH])
    sign_in(app, monkeypatch, found)
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    # Auth's code calls the Database (the model); it needs Stripe's key now.
    use_model(monkeypatch, model_of(edges=[edge_of("service:auth", DB)]))
    monkeypatch.setattr(
        calls,
        "providers",
        lambda declared, folder=None: (
            [("Stripe", "STRIPE_SECRET_KEY")] if folder == "auth" else []
        ),
    )
    monkeypatch.setattr(calls, "provider_keys", lambda: {})
    return TestClient(app)


def failing(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The Database down and the Server failing with it; the Cache fine."""
    down = ComponentStatusType.UNHEALTHY
    sign_in(
        app,
        monkeypatch,
        status_with(
            ComponentStatus(name="backend", status=down, message="No database"),
            ComponentStatus(name="database", status=down, message="Refused"),
            CACHE,
            services=[AUTH],
        ),
    )
    use_runtime(monkeypatch, FakeRuntime(REDIS))
    # What the Server depends on, as the model has it on a stack with a
    # database (this one may have none to read it from).
    needs = edge_of("component:backend", DB, EdgeKind.DEPENDS_ON)
    use_model(monkeypatch, model_of(edges=[needs]))
    return TestClient(app)


def auth_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    """Auth opens up into ``PIECES``; nothing else does."""
    monkeypatch.setattr(
        overseer_zoom,
        "pieces_of",
        lambda subject, model: (
            (PIECES, LINES) if subject == "service:auth" else ([], {})
        ),
    )
    monkeypatch.setattr(
        service_pieces,
        "held",
        lambda subject: PIECES if subject == "service:auth" else [],
    )


def nodes(markup: object) -> set[str]:
    """The map nodes drawn in it."""
    return {str(node.get("data-node")) for node in select(markup, "[data-node]")}


async def recorded(*hops: Hop, status: int = 200) -> Recording:
    """A request to Auth's route that made ``hops``, the server running
    the route spanning it, answered with ``status``."""
    route = Hop((SERVER, "service:auth"), 0.0, 20.0, False, ((ROUTES, 9),))
    return await kept("/api/v1/auth/me", route, *hops, status=status)


def play_steps(html: Any) -> list[dict[str, Any]]:
    """What the player goes through, in order."""
    return json.loads(text(one(html, "script[data-play-steps]")))


def finding_of(check: str, title: str, evidence: tuple[str, ...]) -> Finding:
    """An enforced finding about Auth, at ``evidence``."""
    return Finding(
        check=check,
        subject="service:auth",
        severity="error",
        title=title,
        why="Why it matters.",
        evidence=evidence,
        action="Fix it.",
        fingerprint="0",
    )
