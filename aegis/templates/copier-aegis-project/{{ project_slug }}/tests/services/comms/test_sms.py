"""SMS through Twilio: what it needs set, and what it sends."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.services.comms.domains.telephony.sms import (
    SMSConfigurationError,
    get_sms_status,
    send_sms,
    send_sms_simple,
    validate_sms_config,
)
from app.services.comms.models import MessageStatus, SendSMSRequest

TO = "+15559876543"


async def test_with_every_key_it_is_set_up(keys: Any) -> None:
    status = await get_sms_status()

    assert status["configured"] is True
    assert status["phone_number"] == "+15551234567"
    assert await validate_sms_config() == []


@pytest.mark.parametrize(
    ("missing", "flag", "refusal"),
    [
        ("TWILIO_ACCOUNT_SID", "account_sid_set", "credentials"),
        ("TWILIO_AUTH_TOKEN", "auth_token_set", "credentials"),
        ("TWILIO_PHONE_NUMBER", "phone_number_set", "phone number"),
    ],
)
async def test_without_one_it_says_which_and_sends_nothing(
    keys: Any, twilio: MagicMock, missing: str, flag: str, refusal: str
) -> None:
    setattr(keys, missing, None)

    status = await get_sms_status()
    [error] = await validate_sms_config()

    assert (status["configured"], status[flag]) == (False, False)
    assert missing in error
    with pytest.raises(SMSConfigurationError, match=refusal):
        await send_sms(SendSMSRequest(to=TO, body="Test"))
    twilio.messages.create.assert_not_called()


@pytest.mark.parametrize(("length", "segments"), [(12, 1), (320, 2), (321, 3)])
async def test_a_message_is_sent_and_its_segments_counted(
    keys: Any, twilio: MagicMock, length: int, segments: int
) -> None:
    body = "A" * length

    result = await send_sms(SendSMSRequest(to=TO, body=body))

    twilio.messages.create.assert_called_once_with(
        body=body, to=TO, from_="+15551234567"
    )
    assert (result.sid, result.to, result.segments) == ("SM123456", TO, segments)
    assert result.status == MessageStatus.SENT


async def test_the_simple_form_sends_the_same(keys: Any, twilio: MagicMock) -> None:
    result = await send_sms_simple(to=TO, body="Simple")

    assert result.sid == "SM123456"
    assert twilio.messages.create.call_args.kwargs["body"] == "Simple"
