"""Pollinations, a provider that needs no key: its anonymous tier, and a
key's."""

from typing import Any

import httpx

from app.services.ai.domains.llm import pollinations_provider
from tests.services.ai._keyless import AKeylessProvider


class TestPollinations(AKeylessProvider):
    module = pollinations_provider
    setting = "POLLINATIONS_API_KEY"
    resolve = staticmethod(pollinations_provider.resolve_pollinations_model)
    key = staticmethod(pollinations_provider.pollinations_api_key)
    forget = staticmethod(pollinations_provider.reset_pollinations_model_cache)
    listing = staticmethod(
        lambda listed: [{"name": name, "tier": tier} for name, tier in listed]
    )
    picks = (
        (None, "openai-fast", (), "openai-fast"),
        # Without a key, models above the anonymous tier are never picked.
        (
            None,
            "auto",
            (("gpt-5.4", "flower"), ("openai-fast", "anonymous")),
            "openai-fast",
        ),
        # A key opens the whole catalog; of models it does not know, the first.
        ("a-key", "auto", (("zephyr", "seed"), ("aria-large", "flower")), "aria-large"),
        # No preferred model served: an anonymous one.
        (
            None,
            None,
            (("some-open-model", "anonymous"), ("gpt-5.4", "flower")),
            "some-open-model",
        ),
    )
    fallbacks = {None: pollinations_provider.POLLINATIONS_FALLBACK_MODEL}


class TestAnonymousHttpClient:
    async def test_authorization_header_is_stripped(self) -> None:
        """Anonymous requests must carry NO auth header.

        Pollinations treats any Bearer value (including the OpenAI SDK's
        required placeholder) as an account key and rejects it with a 402,
        so the placeholder must never reach the wire.
        """
        seen: dict[str, Any] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["has_auth"] = "authorization" in request.headers
            return httpx.Response(200, json={})

        client = pollinations_provider.anonymous_async_http_client(
            transport=httpx.MockTransport(handler)
        )
        await client.post(
            "https://text.pollinations.ai/openai/chat/completions",
            headers={"Authorization": "Bearer unused"},
        )
        await client.aclose()

        assert seen["has_auth"] is False
