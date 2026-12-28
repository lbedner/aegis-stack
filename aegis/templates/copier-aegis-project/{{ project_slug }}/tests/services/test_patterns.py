"""The backend patterns, detected from the running app.

Each pattern names its rules with the reason behind them. Whether the
shipped app holds the enforced ones is ``test_service_layout.py``'s.
"""

from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.responses import StreamingResponse
import pytest

from app.core import source_index
from app.services.system import pattern_findings, patterns
from app.services.system.patterns import API_PACKAGE
from app.services.system.route_patterns import ROUTE
from tests._suites import CREATES, serve


def _app_with(path: str, **route: object) -> FastAPI:
    """An app with one route whose handler lives in this test module."""
    app = FastAPI()

    async def handler() -> Response:
        """A handler outside the API package."""
        return Response()

    app.add_api_route(path, handler, **route)  # type: ignore[arg-type]
    return app


@pytest.fixture(autouse=True)
def _no_creates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A route's other rules do not wait on this project's tests, read."""
    serve(monkeypatch, tmp_path / "none", {})


def _findings(app: FastAPI) -> dict[str, list[str]]:
    report = patterns.report(ROUTE, app.routes)
    return {rule.key: [i.label for i in rule.violations] for rule in report.rules}


def test_every_rule_says_why() -> None:
    rules = [r for p in patterns.installed_patterns().values() for r in p.rules]
    assert rules and all(rule.why for rule in rules)


class TestRouteRules:
    def test_a_route_published_from_outside_the_api_is_flagged(self) -> None:
        findings = _findings(_app_with("/partials/thing"))
        assert findings["api-package"] == ["GET /partials/thing"]
        assert findings["versioned"] == ["GET /partials/thing"]
        assert findings["tagged"] == ["GET /partials/thing"]

    def test_a_routes_findings_say_where_and_how_bad(self) -> None:
        report = patterns.report(ROUTE, _app_with("/partials/thing").routes)
        found = {f.check: f for f in pattern_findings.findings(report)}
        assert {"route.api-package", "route.versioned", "route.tagged"} <= set(found)
        assert found["route.api-package"].severity == "error"
        assert found["route.tagged"].severity == "warn"
        (where,) = found["route.tagged"].evidence
        path, _, line = where.rpartition(":")
        assert path == "tests/services/test_patterns.py" and int(line) > 1

    def test_routes_kept_out_of_the_schema_are_not_instances(self) -> None:
        report = patterns.report(
            ROUTE, _app_with("/page", include_in_schema=False).routes
        )
        assert report.instances == []

    def test_a_route_the_api_hides_from_the_schema_is_still_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Hidden, it would answer to no rule."""
        app = _app_with("/api/v1/quiet", include_in_schema=False)
        monkeypatch.setattr(app.routes[-1].endpoint, "__module__", f"{API_PACKAGE}.x")

        assert _findings(app)["tagged"] == ["GET /api/v1/quiet"]

    @pytest.mark.parametrize(
        ("route", "missed"),
        [({}, True), ({"response_model": dict[str, int]}, False)],
    )
    def test_a_step_a_route_skips_is_missed(
        self, route: dict[str, object], missed: bool
    ) -> None:
        report = patterns.report(ROUTE, _app_with("/api/v1/x", **route).routes)

        [instance] = report.instances
        assert ("Response model" in instance.missed) is missed

    @pytest.mark.parametrize(
        "route",
        [
            {"status_code": 204},
            {"response_class": StreamingResponse},
            {"response_model": dict[str, int]},
        ],
    )
    def test_no_content_and_streams_need_no_response_model(
        self, route: dict[str, object]
    ) -> None:
        assert _findings(_app_with("/api/v1/x", **route))["typed"] == []
        assert _findings(_app_with("/api/v1/x"))["typed"] == ["GET /api/v1/x"]


class TestCreates:
    """A route that creates something has a ``Creates`` class: what its
    tests check is not each author's to remember."""

    SPEC = (
        "from tests._crud import Creates\n"
        "class TestNotes(Creates):\n"
        "    path = {path!r}\n"
    )

    @pytest.mark.parametrize(
        ("route", "spec", "broken"),
        [
            ("/api/v1/notes", "/api/v1/notes", False),
            ("/api/v1/notes", "/api/v1/tags", True),
            ("/api/v1/books/{id}/notes", "/api/v1/books/{id}/notes", False),
            ("/api/v1/notes/{kind}", "/api/v1/notes/import", True),
            ("/api/v1/files/{at:path}", "/api/v1/files/{at}", False),
        ],
    )
    def test_its_path_is_a_creates_classs(
        self,
        route: str,
        spec: str,
        broken: bool,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        files = {
            "tests/_crud.py": CREATES,
            "tests/test_notes.py": self.SPEC.format(path=spec),
        }
        serve(monkeypatch, tmp_path, files)
        app = _app_with(route, methods=["POST"], status_code=201)

        assert _findings(app)["has-creates"] == ([f"POST {route}"] if broken else [])

    @pytest.mark.parametrize(("method", "status"), [("POST", 200), ("PUT", 201)])
    def test_nothing_else_is_asked_for_one(
        self, method: str, status: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        serve(monkeypatch, tmp_path, {"tests/_crud.py": CREATES})

        app = _app_with("/api/v1/notes", methods=[method], status_code=status)

        assert _findings(app)["has-creates"] == []

    def test_a_project_without_the_class_is_not_held_to_it(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """No database, or no tests beside the app. Nor said to be checked:
        its routes would all be new breaches the day it gets one."""
        app = _app_with("/api/v1/notes", methods=["POST"], status_code=201)
        assert "has-creates" not in _findings(app)
        assert "route.has-creates" not in patterns.checks()

        serve(monkeypatch, tmp_path, {"tests/_crud.py": CREATES})
        assert "route.has-creates" in patterns.checks()

    def test_it_blocks_a_new_route_and_points_at_its_def(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Not at its decorator, whose first line is often every route's."""
        serve(monkeypatch, tmp_path, {"tests/_crud.py": CREATES})
        app = FastAPI()

        @app.post(
            "/api/v1/notes",
            status_code=201,
        )
        async def create_note() -> None: ...

        report = patterns.report(ROUTE, app.routes)

        (finding,) = [
            f
            for f in pattern_findings.findings(report)
            if f.check == "route.has-creates"
        ]
        (rule,) = [r for r in report.rules if r.key == "has-creates"]
        assert finding.blocking and rule.weight == "blocks new ones"
        at = pattern_findings.place(finding.evidence[0])
        said = pattern_findings.text_at(source_index.project(), *at)
        assert said.startswith("async def create_note(")


class TestThinHandler:
    def test_a_handler_doing_its_own_work_is_flagged(self) -> None:
        app = FastAPI()

        async def busy(limit: int = 50) -> dict[str, int]:
            """Validates and computes by hand."""
            limit = min(limit, 200)
            total = sum(range(limit))
            return {"total": total}

        app.add_api_route("/api/v1/busy", busy, tags=["x"])
        assert _findings(app)["thin"] == ["GET /api/v1/busy"]

    def test_a_one_statement_handler_is_thin(self) -> None:
        assert _findings(_app_with("/api/v1/x", tags=["x"]))["thin"] == []

    def test_a_handler_handed_a_service_passes(self) -> None:
        from app.services.system.health import get_system_status

        app = FastAPI()

        async def status() -> dict[str, bool]:
            """Delegates to a service."""
            return {"ok": bool(await get_system_status())}

        app.add_api_route("/api/v1/status", status, tags=["x"], response_model=None)
        assert _findings(app)["thin"] == []


class TestDiagram:
    def test_bars_count_only_the_routes_a_step_applies_to(self, app: FastAPI) -> None:
        report = patterns.report(ROUTE, app.routes)
        assert [s.label for s in report.steps][0] == "Request"
        for step in report.steps:
            if step.followed is not None:
                assert 0 <= step.followed <= step.applicable <= len(report.instances)

    def test_the_service_stage_is_measured(self, app: FastAPI) -> None:
        report = patterns.report(ROUTE, app.routes)
        (service,) = [s for s in report.steps if s.label == "Service"]
        assert service.followed is not None

    def test_the_canonical_example_follows_every_rule_and_stage(
        self, app: FastAPI
    ) -> None:
        report = patterns.report(ROUTE, app.routes)
        assert report.canonical is not None
        assert report.canonical.findings == []
        route = report.canonical.target
        for step in ROUTE.steps:
            if step.follows and (step.applies is None or step.applies(route)):
                assert step.follows(route), step.label


def test_a_dependency_living_in_a_service_is_not_its_service() -> None:
    """A guard the route depends on (auth's current user) sits in a
    service, but the handler still does its own work."""
    from fastapi import Depends

    from app.core.time import utcnow
    from app.services.system.health import invalidate_status_cache

    app = FastAPI()
    guard = [Depends(invalidate_status_cache)]
    app.add_api_route("/api/v1/now", utcnow, dependencies=guard)
    report = patterns.report(ROUTE, app.routes)
    service = next(s for s in report.steps if s.label == "Service")
    assert service.followed == 0
