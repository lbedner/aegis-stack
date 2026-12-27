"""Voice calls through Twilio: what they need set, and what is asked for."""

from typing import Any
from unittest.mock import MagicMock

import pytest

from app.services.comms.domains.telephony.calls import (
    CallConfigurationError,
    get_call_status,
    make_call,
    make_call_simple,
    validate_call_config,
)
from app.services.comms.models import CallStatus, MakeCallRequest

CALL: dict[str, Any] = {"to": "+15559876543", "twiml_url": "https://example.com/twiml"}


async def test_with_every_key_it_is_set_up(keys: Any) -> None:
    assert (await get_call_status())["configured"] is True
    assert await validate_call_config() == []


@pytest.mark.parametrize(
    ("missing", "flag", "refusal"),
    [
        ("TWILIO_ACCOUNT_SID", "account_sid_set", "credentials"),
        ("TWILIO_AUTH_TOKEN", "auth_token_set", "credentials"),
        ("TWILIO_PHONE_NUMBER", "phone_number_set", "phone number"),
    ],
)
async def test_without_one_it_says_which_and_calls_nobody(
    keys: Any, twilio: MagicMock, missing: str, flag: str, refusal: str
) -> None:
    setattr(keys, missing, None)

    status = await get_call_status()
    [error] = await validate_call_config()

    assert (status["configured"], status[flag]) == (False, False)
    assert missing in error
    with pytest.raises(CallConfigurationError, match=refusal):
        await make_call(MakeCallRequest(**CALL))
    twilio.calls.create.assert_not_called()


async def test_a_call_is_made_as_asked(keys: Any, twilio: MagicMock) -> None:
    result = await make_call(MakeCallRequest(**CALL, timeout=60))

    twilio.calls.create.assert_called_once_with(
        url=CALL["twiml_url"], to=CALL["to"], from_="+15551234567", timeout=60
    )
    assert (result.sid, result.to) == ("CA123456", CALL["to"])
    assert result.status == CallStatus.QUEUED


async def test_the_simple_form_calls_the_same(keys: Any, twilio: MagicMock) -> None:
    result = await make_call_simple(**CALL)

    assert result.sid == "CA123456"
    assert twilio.calls.create.call_args.kwargs["url"] == CALL["twiml_url"]
