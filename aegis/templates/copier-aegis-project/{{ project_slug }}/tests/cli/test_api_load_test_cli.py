"""
Tests for HTTP load-test CLI commands.

The CLI is a thin wrapper around ``APILoadTestService`` and
``discovery.list_routes``. These tests mock both at the CLI-module
boundary so they don't need a running FastAPI app or Redis instance.
"""

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.load_test.api.auth import auth_installed
from app.services.load_test.api.models import (
    APILoadTestConfiguration,
    APILoadTestMetrics,
    APILoadTestResult,
    ErrorSample,
    RouteInfo,
)
from tests._cli import invoke

CLI = "app.cli.api_load_test"


def _make_result(test_id: str = "t1", failures: int = 0) -> APILoadTestResult:
    sent = 10
    completed = sent - failures
    return APILoadTestResult(
        status="completed",
        test_id=test_id,
        configuration=APILoadTestConfiguration(
            test_id=test_id,
            method="GET",
            path="/health",
            requests=sent,
            clients=2,
        ),
        metrics=APILoadTestMetrics(
            tasks_sent=sent,
            tasks_completed=completed,
            tasks_failed=failures,
            total_duration_seconds=1.0,
            overall_throughput=float(sent),
            failure_rate_percent=(failures / sent * 100),
            completion_percentage=(completed / sent * 100),
            latency_ms_p50=10.0,
            latency_ms_p95=25.0,
            latency_ms_p99=40.0,
            latency_ms_max=50.0,
            status_codes={200: completed, **({500: failures} if failures else {})},
            errors=(
                [ErrorSample(request_index=0, error_type="HTTP500", message="x")]
                if failures
                else []
            ),
        ),
        start_time="2026-05-17T14:00:00+00:00",
        end_time="2026-05-17T14:00:01+00:00",
    )


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """The service every command asks; a run of it answers ten good requests."""
    service = MagicMock()
    service.run = AsyncMock(return_value=_make_result())
    monkeypatch.setattr(f"{CLI}.APILoadTestService", MagicMock(return_value=service))
    return service


@pytest.fixture(autouse=True)
def _no_app(monkeypatch: pytest.MonkeyPatch) -> None:
    """Booting the real app would open its lifespan and its database."""
    monkeypatch.setattr(f"{CLI}._get_fastapi_app", MagicMock())


@pytest.fixture
def routes(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """``list_routes``, answering what a test gives it."""
    routes = MagicMock(return_value=[])
    monkeypatch.setattr(f"{CLI}.list_routes", routes)
    return routes


def _accounts(monkeypatch: pytest.MonkeyPatch, has: str) -> None:
    """A stack that ``has`` a user and an admin to sign in as, or neither."""

    async def bearer(role: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {role}"}

    monkeypatch.setattr(f"{CLI}_auth.auth_installed", lambda: "user" in has)
    monkeypatch.setattr(f"{CLI}_auth.admin_available", lambda: "admin" in has)
    monkeypatch.setattr(f"{CLI}_auth.bearer_header", bearer)
    monkeypatch.setattr(f"{CLI}_auth.email_for", str)


def _printed(*args: str) -> str:
    """What ``api-load-test <args>`` printed, having succeeded."""
    result = invoke(["api-load-test", *args])
    assert result.exit_code == 0, result.output
    return result.output


def _run(*args: str) -> str:
    return _printed("run", *args, "-n", "10", "-c", "2", "--in-process")


def _config(service: MagicMock) -> APILoadTestConfiguration:
    """The configuration the one run was given."""
    service.run.assert_awaited_once()
    return service.run.call_args.args[0]


@pytest.mark.parametrize(
    ("command", "says"),
    [
        ((), ("list", "run", "results", "recent")),
        (("list",), ("machine-readable JSON",)),
        # The option's description, not its flag: rich drops a long flag
        # (``--method``) for its alias (``-m``) where columns are narrow.
        (("run",), ("HTTP method", "Total requests", "Concurrent")),
    ],
    ids=["group", "list", "run"],
)
def test_help_says_what_each_command_takes(
    command: tuple[str, ...], says: tuple[str, ...]
) -> None:
    said = _printed(*command, "--help")
    assert [word for word in says if word not in said] == []


class TestListCommand:
    def test_list_renders_routes(self, routes: MagicMock) -> None:
        """PARAMS is a column only where a route has placeholders: a stack
        with none shouldn't get a noisy empty one."""
        health = RouteInfo(
            method="GET", path="/health", requires_auth=False, tags=["sys"]
        )
        user = RouteInfo(
            method="POST",
            path="/users/{user_id}",
            requires_auth=True,
            tags=["users"],
            path_params=["user_id"],
        )
        routes.return_value = [health]
        said = _printed("list")
        assert "GET" in said and "/health" in said and "PARAMS" not in said

        routes.return_value = [health, user]
        said = _printed("list")
        assert "POST" in said and "/users/{user_id}" in said and "PARAMS" in said

    def test_list_passes_auth_dependency_when_available(
        self, routes: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When the project has an auth service, the CLI must hand its auth
        callable to ``list_routes`` — otherwise the AUTH column always says
        ``no`` and the table lies."""
        dependency = object()
        monkeypatch.setattr(f"{CLI}._get_auth_dependency", lambda: dependency)
        assert "No routes discovered" in _printed("list")
        assert routes.call_args.kwargs["auth_dependency"] is dependency

    def test_list_json_output(self, routes: MagicMock) -> None:
        routes.return_value = [
            RouteInfo(method="GET", path="/health", requires_auth=False, tags=[]),
        ]
        (route,) = json.loads(_printed("list", "--json"))
        assert (route["method"], route["path"]) == ("GET", "/health")


class TestRunCommand:
    def test_run_basic(self, service: MagicMock) -> None:
        assert "/health" in _run("/health")
        config = _config(service)
        assert (config.path, config.requests, config.clients) == ("/health", 10, 2)
        assert config.in_process is True

    @pytest.mark.parametrize(
        ("args", "sent"),
        [
            pytest.param(
                ("/users/{user_id}", "--path-param", "user_id=abc-123"),
                {"path_params": {"user_id": "abc-123"}},
                id="path_param",
            ),
            pytest.param(
                ("/i/{a}/{b}", "--path-param", "a=42", "--path-param", "b=u-9"),
                {"path_params": {"a": "42", "b": "u-9"}},
                id="path_params",
            ),
            pytest.param(
                ("/echo", "--method", "POST", "--payload", '{"value": 42}'),
                {"method": "POST", "payload": {"value": 42}},
                id="payload",
            ),
            # ``--anon`` sends no sign-in, whatever the stack has.
            pytest.param(
                ("/x", "--header", "X-A=hello", "--header", "X-B=world", "--anon"),
                {"headers": {"X-A": "hello", "X-B": "world"}, "auth_as": None},
                id="headers_and_anon",
            ),
        ],
    )
    def test_each_option_reaches_the_run(
        self, service: MagicMock, args: tuple[str, ...], sent: dict[str, Any]
    ) -> None:
        _run(*args)
        assert _config(service).model_dump(include=set(sent)) == sent

    def test_run_without_required_path_param_exits_nonzero(self) -> None:
        """Running a templated path without supplying ``--path-param`` must
        surface a friendly error (from the service's substitution check),
        not silently 404 against ``{user_id}``."""
        result = invoke(["api-load-test", "run", "/users/{user_id}", "--in-process"])
        assert result.exit_code == 2
        assert "user_id" in result.output

    def test_endpoint_errors_are_data_not_a_verdict(self, service: MagicMock) -> None:
        """A load test that completed its requests succeeded as a test,
        regardless of how the endpoint responded: exit 0 (users gate CI on
        ``--json`` themselves), and stats with no pass or fail. Whether the
        endpoint behaved correctly is for the operator to decide."""
        service.run.return_value = _make_result(failures=10)
        said = _run("/health")
        assert "PASSED" not in said and "FAILED" not in said

    def test_run_auto_authenticates_by_default(
        self, service: MagicMock, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no auth flag, requests are auto-authenticated when the auth
        service is installed, so gated routes work without manual login."""
        # Patched where it is CALLED: ``bearer_header`` reads this name from
        # its own module. (``_get_auth_dependency`` above is the opposite case
        # - the ``list`` command reads it from ``api_load_test``'s globals.)
        monkeypatch.setattr(
            "app.services.load_test.api.auth.ensure_load_test_user", AsyncMock()
        )
        _run("/health")
        config = _config(service)
        if auth_installed():
            assert config.headers["Authorization"].startswith("Bearer ")
            assert config.auth_as in {"admin", "user"}
        else:
            assert "Authorization" not in config.headers
            assert config.auth_as is None

    @pytest.mark.parametrize(
        ("has", "asked", "role"),
        [
            # What the stack has to sign in as; what a run asks for; who it is.
            ("user admin", [], "admin"),
            ("user admin", ["--as-user"], "user"),
            ("user admin", ["--as-admin"], "admin"),
            ("user admin", ["--anon"], None),
            ("user admin", ["--header", "authorization=Bearer mine"], None),
            ("user", [], "user"),
            ("", [], None),
        ],
    )
    def test_who_a_run_signs_in_as(
        self,
        service: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        has: str,
        asked: list[str],
        role: str | None,
    ) -> None:
        _accounts(monkeypatch, has)

        _run("/health", *asked)

        config = _config(service)
        assert config.auth_as == role
        assert config.headers.get("Authorization") == (role and f"Bearer {role}")

    @pytest.mark.parametrize(
        ("has", "asked"),
        [
            ("user admin", ["--as-user", "--anon"]),
            ("user", ["--as-admin"]),
            ("", ["--as-admin"]),
            ("", ["--as-user"]),
        ],
    )
    def test_nobody_is_signed_in_as_who_there_is_not(
        self,
        service: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        has: str,
        asked: list[str],
    ) -> None:
        _accounts(monkeypatch, has)

        assert invoke(["api-load-test", "run", "/health", *asked]).exit_code == 2
        service.run.assert_not_awaited()

    def test_run_json_output(self, service: MagicMock) -> None:
        payload = json.loads(_run("/health", "--json"))
        assert payload["test_id"] == "t1"
        assert payload["metrics"]["tasks_sent"] == 10


class TestKeptRuns:
    def test_results_replays_a_run_and_exits_nonzero_without_it(
        self, service: MagicMock
    ) -> None:
        service.get_result = AsyncMock(side_effect=[_make_result("found"), None])
        assert "found" in _printed("results", "found")
        assert invoke(["api-load-test", "results", "missing"]).exit_code == 1

    def test_recent_lists_runs_up_to_its_limit(self, service: MagicMock) -> None:
        runs = [_make_result("r1"), _make_result("r2")]
        service.list_recent = AsyncMock(side_effect=[runs, []])
        said = _printed("recent", "--limit", "3")
        assert "r1" in said and "r2" in said
        service.list_recent.assert_awaited_once_with(3)
        assert "No recent test runs" in _printed("recent")
