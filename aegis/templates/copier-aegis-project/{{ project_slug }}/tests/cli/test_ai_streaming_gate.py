"""``ai chat`` streams where the provider can (``supports_streaming``): the
keyless ones (public, pollinations) refuse ``stream=true``, so their answer
is asked for whole."""

import pytest

from app.cli.ai.shared import _use_streaming
from app.services.ai.models import AIProvider


@pytest.mark.parametrize(
    ("provider", "requested", "streams"),
    [
        (AIProvider.PUBLIC, True, False),
        (AIProvider.POLLINATIONS, True, False),
        (AIProvider.OPENAI, True, True),
        (AIProvider.OPENAI, False, False),
    ],
)
def test_it_streams_where_asked_and_the_provider_can(
    provider: AIProvider, requested: bool, streams: bool
) -> None:
    assert _use_streaming(provider, requested) is streams
