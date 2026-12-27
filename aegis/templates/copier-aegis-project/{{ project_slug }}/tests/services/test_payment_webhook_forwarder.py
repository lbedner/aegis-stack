"""
Tests for the Overseer Stripe webhook auto-forwarder.

The hook launches ``stripe listen`` as a subprocess when the gate
passes and populates a runtime webhook secret for the payment provider.
These tests exercise each gate branch plus the secret-parse and
shutdown paths with the subprocess fully mocked — no real stripe-cli
invocation.
"""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.components.backend.shutdown import (
    payment_webhook_forwarder as shutdown_mod,
)
from app.components.backend.startup import payment_webhook_forwarder as startup_mod
from app.services.payment.adapters.providers import stripe as stripe_provider_mod
from app.services.payment.adapters.providers.stripe import StripeProvider

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset_module_state() -> Generator[None]:
    """Clear the runtime secret and subprocess handle between tests."""
    stripe_provider_mod._RUNTIME_WEBHOOK_SECRET = None
    startup_mod.forwarder_process = None
    yield
    stripe_provider_mod._RUNTIME_WEBHOOK_SECRET = None
    startup_mod.forwarder_process = None


def _keys(
    secret_key: str = "sk_test_abc", webhook_secret: str = ""
) -> dict[str, str | None]:
    """The Stripe keys in effect, as ``secrets.get_many`` hands them over."""
    return {"STRIPE_SECRET_KEY": secret_key, "STRIPE_WEBHOOK_SECRET": webhook_secret}


@contextmanager
def _fake_settings(
    secret_key: str = "sk_test_abc",
    webhook_secret: str = "",
    port: int = 8000,
) -> Iterator[None]:
    """The port from settings, the keys from ``app.core.secrets``."""
    with (
        patch.object(startup_mod, "settings", SimpleNamespace(PORT=port)),
        patch.object(
            startup_mod.secrets,
            "get_many",
            AsyncMock(return_value=_keys(secret_key, webhook_secret)),
        ),
    ):
        yield


@contextmanager
def _stripe_cli(at: str | None = "/usr/local/bin/stripe") -> Iterator[MagicMock]:
    """``stripe`` where it says; the ``Popen`` that ran it. It prints its
    banner, then ``""`` ends the background drain."""
    banner = "Ready! Your webhook signing secret is whsec_abc123XYZ (^C to quit)\n"
    running = MagicMock()
    running.stdout.readline.side_effect = [banner, ""]
    with (
        patch.object(startup_mod.shutil, "which", return_value=at),
        patch.object(startup_mod.subprocess, "Popen", return_value=running) as popen,
    ):
        yield popen


# ---------------------------------------------------------------------------
# Gate branches
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("keys", "cli", "reason"),
    [
        (_keys(secret_key="sk_live_abc"), "/bin/stripe", "not a test key"),
        (_keys(webhook_secret="whsec_user_set"), "/bin/stripe", "set explicitly"),
        (_keys(), None, "Stripe CLI not installed"),
        (_keys(), "/bin/stripe", ""),
    ],
    ids=["live-key", "own-secret", "no-cli", "forwards"],
)
def test_it_forwards_or_says_why_not(
    keys: dict[str, str | None], cli: str | None, reason: str
) -> None:
    with _stripe_cli(cli):
        ok, said = startup_mod._should_auto_forward(keys)

    assert ok is (reason == "")
    assert reason in said if reason else said == ""


# ---------------------------------------------------------------------------
# Full startup with a mocked subprocess
# ---------------------------------------------------------------------------


class TestForwarderStartup:
    """End-to-end path: gate passes → Popen → secret line parsed → stored."""

    async def test_startup_skips_when_gate_fails(self) -> None:
        """Skip path must never touch subprocess or the runtime secret."""
        with _fake_settings(secret_key="sk_live_abc"), _stripe_cli() as popen:
            await startup_mod.startup_payment_webhook_forwarder()

        popen.assert_not_called()
        assert startup_mod.forwarder_process is None
        assert stripe_provider_mod._RUNTIME_WEBHOOK_SECRET is None

    async def test_startup_listens_with_our_key_and_keeps_the_secret_it_prints(
        self,
    ) -> None:
        """The key is handed over, so no ``stripe login`` is required."""
        with _fake_settings(secret_key="sk_test_abc123"), _stripe_cli() as popen:
            await startup_mod.startup_payment_webhook_forwarder()

        args = popen.call_args[0][0]
        assert args[:4] == ["stripe", "listen", "--api-key", "sk_test_abc123"]
        assert "--forward-to" in args
        assert startup_mod.forwarder_process is popen.return_value
        assert stripe_provider_mod._RUNTIME_WEBHOOK_SECRET == "whsec_abc123XYZ"

    @pytest.mark.parametrize(("platform", "tied"), [("linux", True), ("darwin", False)])
    async def test_the_forwarder_dies_with_the_server_on_linux(
        self, platform: str, tied: bool
    ) -> None:
        """A hot reload that times out shutting down never runs the
        shutdown hook; on Linux the kernel stops ``stripe listen`` with
        its server instead, so reloads leave none behind (2026-10-24:
        four orphans, 35 MB each, turned the Server red)."""
        with (
            _fake_settings(),
            _stripe_cli() as popen,
            patch.object(startup_mod.sys, "platform", platform),
        ):
            await startup_mod.startup_payment_webhook_forwarder()

        hook = popen.call_args.kwargs.get("preexec_fn")
        assert hook is (startup_mod._dies_with_server if tied else None)


# ---------------------------------------------------------------------------
# Shutdown
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("stuck", [False, True])
async def test_shutdown_ends_it_and_kills_one_that_will_not(stuck: bool) -> None:
    running = MagicMock()
    running.poll.return_value = None
    running.wait.side_effect = Exception("timeout") if stuck else None
    startup_mod.forwarder_process = running

    await shutdown_mod.shutdown_payment_webhook_forwarder()

    running.terminate.assert_called_once()
    running.wait.assert_called()
    assert running.kill.call_count == stuck
    assert startup_mod.forwarder_process is None


async def test_shutdown_with_nothing_running() -> None:
    await shutdown_mod.shutdown_payment_webhook_forwarder()
    assert startup_mod.forwarder_process is None


# ---------------------------------------------------------------------------
# StripeProvider picks up the runtime override
# ---------------------------------------------------------------------------


class TestStripeProviderVerifyWebhook:
    """``verify_webhook`` must return a WebhookEvent with a plain-dict
    ``data`` field, not a ``stripe.StripeObject`` — the previous bug.

    Regression: ``stripe.StripeObject`` is dict-like but not a ``dict``
    instance. Pydantic v2 ``dict[str, Any]`` refuses to coerce it, and
    the workaround ``dict(obj)`` raises ``KeyError: 0`` on some event
    types (e.g. ``product.created``). Fix re-parses the verified raw
    JSON payload, giving us plain nested dicts.
    """

    async def test_verify_webhook_returns_plain_dict_data(self) -> None:
        """Real-shape Stripe payload → WebhookEvent.data is a dict."""
        session = {"id": "cs_test_123", "amount_total": 2500, "customer": None}
        payload = {
            "id": "evt_test",
            "object": "event",
            "type": "checkout.session.completed",
            "data": {"object": session},
        }
        provider = StripeProvider()
        provider._webhook_secret = "whsec_test"

        with patch.object(
            stripe_provider_mod.stripe.Webhook,
            "construct_event",
            return_value=MagicMock(type="checkout.session.completed"),
        ):
            result = await provider.verify_webhook(json.dumps(payload).encode(), "sig")

        assert result.event_type == "checkout.session.completed"
        assert type(result.data) is dict
        assert result.data == session


class TestStripeProviderRuntimeOverride:
    """``verify_webhook`` checks against the runtime secret first, then the
    one in effect from ``app.core.secrets``."""

    async def _secret_used(self) -> str:
        seen: dict[str, str] = {}

        def construct(payload: bytes, signature: str, secret: str) -> SimpleNamespace:
            seen["secret"] = secret
            return SimpleNamespace(type="checkout.session.completed")

        with (
            patch.object(
                stripe_provider_mod.stripe.Webhook,
                "construct_event",
                side_effect=construct,
            ),
            patch.object(
                stripe_provider_mod.secrets,
                "get",
                AsyncMock(return_value="whsec_from_env"),
            ),
        ):
            await StripeProvider().verify_webhook(b"{}", "sig")
        return seen["secret"]

    async def test_provider_prefers_runtime_secret(self) -> None:
        stripe_provider_mod.set_runtime_webhook_secret("whsec_from_runtime")
        assert await self._secret_used() == "whsec_from_runtime"

    async def test_provider_falls_back_to_the_secret_in_effect(self) -> None:
        assert stripe_provider_mod._RUNTIME_WEBHOOK_SECRET is None
        assert await self._secret_used() == "whsec_from_env"
