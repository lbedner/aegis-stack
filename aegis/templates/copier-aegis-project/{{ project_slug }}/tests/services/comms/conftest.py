"""Every comms key set, and Resend and Twilio answering without a network."""

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from tests.services.comms._settings import secret_settings


@pytest.fixture
def keys() -> Iterator[Any]:
    """Assign ``None`` to one to take it away."""
    with secret_settings() as said:
        said.RESEND_API_KEY = "re_test_key"
        said.RESEND_FROM_EMAIL = "test@example.com"
        said.SUPPORT_REPLY_TO_EMAIL = None
        said.TWILIO_ACCOUNT_SID = "ACtest123"
        said.TWILIO_AUTH_TOKEN = "auth_token"
        said.TWILIO_PHONE_NUMBER = "+15551234567"
        yield said


@pytest.fixture
def resend() -> Iterator[MagicMock]:
    """Resend's ``send``."""
    with patch("app.services.comms.adapters.resend.messages.resend.Emails.send") as it:
        it.return_value = {"id": "email-123"}
        yield it


@pytest.fixture
def twilio() -> Iterator[MagicMock]:
    """Twilio's client."""
    with patch("app.services.comms.adapters.twilio.client.Client") as client:
        client.return_value.messages.create.return_value.sid = "SM123456"
        client.return_value.calls.create.return_value.sid = "CA123456"
        yield client.return_value
