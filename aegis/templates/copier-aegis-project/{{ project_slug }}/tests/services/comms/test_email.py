"""Email through Resend: what it needs set, and what it sends."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.services.comms.adapters.resend.messages import (
    EmailConfigurationError,
    EmailError,
    get_email_status,
    send_email,
    send_email_simple,
    validate_email_config,
)
from app.services.comms.health import check_comms_service_health
from app.services.comms.models import MessageStatus, SendEmailRequest
from tests.services.comms._settings import COMMS_KEYS

EMAIL: dict[str, Any] = {"to": ["user@example.com"], "subject": "Test"}


async def test_with_both_keys_it_is_set_up(keys: Any) -> None:
    status = await get_email_status()

    assert status["configured"] is True
    assert status["from_email"] == "test@example.com"
    assert await validate_email_config() == []


@pytest.mark.parametrize(
    ("missing", "flag", "refusal"),
    [
        ("RESEND_API_KEY", "api_key_set", "RESEND_API_KEY"),
        ("RESEND_FROM_EMAIL", "from_email_set", "No sender email"),
    ],
)
async def test_without_one_it_says_which_and_sends_nothing(
    keys: Any, resend: MagicMock, missing: str, flag: str, refusal: str
) -> None:
    setattr(keys, missing, None)

    status = await get_email_status()
    [error] = await validate_email_config()

    assert (status["configured"], status[flag]) == (False, False)
    assert missing in error
    with pytest.raises(EmailConfigurationError, match=refusal):
        await send_email(SendEmailRequest(**EMAIL, text="Test"))
    resend.assert_not_called()


async def test_an_email_with_nothing_in_it_is_not_sent(
    keys: Any, resend: MagicMock
) -> None:
    with pytest.raises(EmailError, match="'text' or 'html' content is required"):
        await send_email(SendEmailRequest(**EMAIL))
    resend.assert_not_called()


@pytest.mark.parametrize("body", [{"text": "Hello"}, {"html": "<h1>Hello</h1>"}])
async def test_an_email_is_sent_as_written(
    keys: Any, resend: MagicMock, body: dict[str, str]
) -> None:
    result = await send_email(SendEmailRequest(**EMAIL, **body))

    resend.assert_called_once_with({"from": "test@example.com", **EMAIL, **body})
    assert (result.id, result.to) == ("email-123", ["user@example.com"])
    assert result.status == MessageStatus.SENT


@pytest.mark.parametrize(
    "to", ["one@example.com", ["one@example.com", "two@example.com"]]
)
async def test_the_simple_form_takes_one_address_or_several(
    keys: Any, resend: MagicMock, to: str | list[str]
) -> None:
    result = await send_email_simple(to=to, subject="Test", text="Hello")

    assert result.id == "email-123"
    assert resend.call_args.args[0]["to"] == ([to] if isinstance(to, str) else to)


@pytest.mark.parametrize(
    ("missing", "status", "channels"),
    [
        ([], "healthy", ["email", "sms", "voice"]),
        (["RESEND_API_KEY"], "info", ["sms", "voice"]),
        (["RESEND_FROM_EMAIL"], "info", ["sms", "voice"]),
        (["TWILIO_ACCOUNT_SID"], "info", ["email"]),
        (["TWILIO_AUTH_TOKEN"], "info", ["email"]),
        (["TWILIO_PHONE_NUMBER"], "info", ["email"]),
        (["RESEND_API_KEY", "TWILIO_AUTH_TOKEN"], "warning", []),
    ],
)
async def test_its_health_is_of_the_channels_that_can_send(
    keys: Any, missing: list[str], status: str, channels: list[str]
) -> None:
    for name in missing:
        setattr(keys, name, None)

    health = await check_comms_service_health()

    told = " ".join(health.metadata.get("configuration_warnings", []))
    assert (health.status, health.metadata["capabilities"]) == (status, channels)
    assert [name for name in COMMS_KEYS if name in told] == missing
