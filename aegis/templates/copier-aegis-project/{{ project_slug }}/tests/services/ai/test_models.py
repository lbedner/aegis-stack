"""Tests for AI service models and provider functions."""

import pytest

from app.services.ai.models import (
    AIProvider,
    ProviderCapabilities,
    get_free_providers,
    get_provider_capabilities,
)


def test_the_free_providers_are_the_local_and_the_keyless_ones() -> None:
    """Providers themselves, not their names: a caller asks if its own is in
    here. Groq, Google and Cohere advertise free tiers that are rate-limited
    or behind signing up, so they are paid here."""
    free = get_free_providers()

    assert all(isinstance(provider, AIProvider) for provider in free)
    assert set(free) == {
        AIProvider.OLLAMA,
        AIProvider.LLAMACPP,
        AIProvider.SPLASH,
        AIProvider.PUBLIC,
        AIProvider.POLLINATIONS,
    }


@pytest.mark.parametrize(
    ("provider", "streams", "calls_tools", "sees"),
    [
        (AIProvider.OPENAI, True, True, True),
        (AIProvider.GROQ, True, False, False),
        (AIProvider.PUBLIC, False, False, False),
        # Its anonymous tier refuses ``stream=true``.
        (AIProvider.POLLINATIONS, False, False, False),
    ],
)
def test_a_provider_is_known_by_what_it_can_do(
    provider: AIProvider, streams: bool, calls_tools: bool, sees: bool
) -> None:
    can = get_provider_capabilities(provider)

    assert (
        can.supports_streaming,
        can.supports_function_calling,
        can.supports_vision,
    ) == (streams, calls_tools, sees)


def test_every_provider_has_its_own_capabilities_and_says_if_it_is_free() -> None:
    free = get_free_providers()

    for provider in AIProvider:
        can = get_provider_capabilities(provider)
        assert can.provider == provider
        assert can.free_tier_available is (provider in free), provider


def test_a_providers_name_is_its_value() -> None:
    """Kept in ``.env`` and in the rows of what was used, and compared as
    text by whoever reads them."""
    names = ["openai", "anthropic", "google", "groq", "mistral", "cohere", "public"]

    assert [AIProvider(name).name for name in names] == [n.upper() for n in names]
    assert AIProvider.PUBLIC == "public"


def test_a_provider_streams_and_does_no_more_unless_it_is_said() -> None:
    can = ProviderCapabilities(provider=AIProvider.PUBLIC)

    assert can.supports_streaming is True
    assert not (
        can.supports_function_calling or can.supports_vision or can.free_tier_available
    )
