"""Each process reports its traces under its own name, in the stack's
namespace (``logfire_tracing.configure_logfire``): the webserver, the
worker and the scheduler of one stack are told apart and kept together."""

from importlib.util import find_spec
import os
import runpy
from typing import Any

import logfire
import pytest

from app.components.backend.middleware import logfire_tracing
from app.core.config import settings

# What the SDK reads of the spans it holds back when Logfire is slow: with
# no bound they fill the container's memory.
CAPS = (
    "OTEL_BSP_MAX_QUEUE_SIZE",
    "OTEL_BSP_MAX_EXPORT_BATCH_SIZE",
    "OTEL_BSP_EXPORT_TIMEOUT",
    "OTEL_BSP_SCHEDULE_DELAY",
)


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What ``logfire.configure`` was called with; the instrumentations
    it goes on to install, no-ops."""
    seen: dict[str, Any] = {}

    def configure(**given: Any) -> None:
        seen.update(given, caps=[os.environ.get(name) for name in CAPS])

    monkeypatch.setattr(settings, "LOGFIRE_TOKEN", "test-token")
    monkeypatch.setattr(logfire_tracing, "_configured", None)
    monkeypatch.setattr(logfire, "configure", configure)
    for name in dir(logfire):
        if name.startswith("instrument_"):
            monkeypatch.setattr(logfire, name, lambda *a, **kw: None)
    monkeypatch.setattr(
        logfire_tracing,
        "_harden_pydantic_ai_result_serializer",
        lambda: None,
        raising=False,
    )
    # A copy, so that what is set is taken back.
    kept = {k: v for k, v in os.environ.items() if not k.startswith("OTEL_")}
    monkeypatch.setattr(os, "environ", kept)
    return seen


@pytest.mark.parametrize("unit", ["webserver", "worker", "scheduler"])
def test_a_process_reports_its_own_name_in_the_stacks_namespace(
    configured: dict[str, Any], unit: str
) -> None:
    assert logfire_tracing.configure_logfire(unit)
    assert configured["service_name"] == unit
    assert configured["service_version"] == settings.BUILD_ID
    assert configured["environment"] == settings.APP_ENV
    attributes = os.environ["OTEL_RESOURCE_ATTRIBUTES"]
    assert f"service.namespace={settings.PROJECT_NAME}" in attributes


# Those of this stack with an entrypoint of their own.
UNITS = [u for u in ("worker", "scheduler") if find_spec(f"app.entrypoints.{u}")]


@pytest.mark.parametrize("unit", UNITS)
def test_an_entrypoint_names_its_own_process(
    monkeypatch: pytest.MonkeyPatch, unit: str
) -> None:
    named: list[str | None] = []
    monkeypatch.setattr(
        logfire_tracing,
        "install_auto_tracing",
        lambda *_, unit=None: named.append(unit),
    )

    runpy.run_module(f"app.entrypoints.{unit}")

    assert named == [unit]


def test_it_is_handed_the_token_and_what_it_may_hold(
    configured: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Logfire looks for a token in the process environment, where ``.env``
    never puts one, and raises: the app stopped importing."""
    monkeypatch.setenv(CAPS[0], "7")
    assert logfire_tracing.configure_logfire()
    assert configured["token"] == "test-token"
    asked = [str(getattr(settings, name)) for name in CAPS[1:]]
    assert configured["caps"] == ["7", *asked]


def test_with_no_token_nothing_is_set_up(
    configured: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "LOGFIRE_TOKEN", "")
    assert not logfire_tracing.configure_logfire()
    assert configured == {}
