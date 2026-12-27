"""LLM7.io, the public provider: its anonymous tier, and a key's."""

from app.services.ai.domains.llm import public_provider
from tests.services.ai._keyless import AKeylessProvider


class TestLLM7(AKeylessProvider):
    module = public_provider
    setting = "LLM7_API_KEY"
    resolve = staticmethod(public_provider.resolve_public_model)
    key = staticmethod(public_provider.public_api_key)
    forget = staticmethod(public_provider.reset_public_model_cache)
    listing = staticmethod(
        lambda listed: {"data": [{"id": name, "tier": tier} for name, tier in listed]}
    )
    picks = (
        (None, "deepseek-v4-flash", (), "deepseek-v4-flash"),
        # Without a key, premium (pro) models are never picked.
        (
            None,
            "auto",
            (
                ("gpt-5.4-mini", "pro"),
                ("claude-sonnet-5", "pro"),
                ("gpt-oss:20b", "turbo"),
            ),
            "gpt-oss:20b",
        ),
        (
            "a-key",
            "auto",
            (("gpt-oss:20b", "turbo"), ("gpt-5.4-mini", "pro")),
            "gpt-5.4-mini",
        ),
        # No preferred anonymous model served: one that needs no key.
        (
            None,
            None,
            (("some-open-model", "turbo"), ("gpt-5.4", "pro")),
            "some-open-model",
        ),
    )
    fallbacks = {
        None: public_provider.ANONYMOUS_FALLBACK_MODEL,
        "a-key": public_provider.KEYED_FALLBACK_MODEL,
    }
    keyless = "unused"
