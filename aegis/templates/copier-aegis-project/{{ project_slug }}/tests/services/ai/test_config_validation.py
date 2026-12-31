"""``AIServiceConfig``: what is wrong with it as set, and what an agent
lays over it."""

from types import SimpleNamespace

import pytest

from app.services.ai.domains.llm.config import AIServiceConfig
from app.services.ai.models import AIProvider


class _NoKeysSettings:
    """Settings stand-in with no provider API keys configured."""


class TestKeylessProvidersValidate:
    @pytest.mark.parametrize(
        "provider",
        [AIProvider.PUBLIC, AIProvider.OLLAMA, AIProvider.POLLINATIONS],
    )
    async def test_keyless_provider_validates_without_api_key(
        self, provider: AIProvider
    ) -> None:
        """Keyless providers must not be flagged as missing an API key."""
        config = AIServiceConfig(provider=provider)

        assert await config.validate_configuration(_NoKeysSettings()) == []

    @pytest.mark.parametrize(
        ("provider", "name", "key"),
        [
            (AIProvider.OPENAI, "openai", "OPENAI_API_KEY"),
            # Not its name in capitals: settings refuse a name they do not
            # know, so the wrong one in ``.env`` stops the app from starting.
            (AIProvider.OPENROUTER, "openrouter", "OPEN_ROUTER_API_KEY"),
        ],
    )
    async def test_a_missing_key_is_said_by_the_name_settings_read(
        self, provider: AIProvider, name: str, key: str
    ) -> None:
        config = AIServiceConfig(provider=provider)

        assert await config.validate_configuration(_NoKeysSettings()) == [
            f"Missing API key for {name} provider. Set {key} environment variable."
        ]


@pytest.mark.parametrize(
    ("model_id", "provider", "runs_on"),
    [
        (None, None, ("active", AIProvider.OLLAMA)),
        ("qwen3:4b", None, ("qwen3:4b", AIProvider.OLLAMA)),
        ("gpt-6-luna", AIProvider.OPENAI, ("gpt-6-luna", AIProvider.OPENAI)),
    ],
)
def test_an_agent_overlays_its_sampling_and_any_model_it_pins(
    model_id: str | None, provider: AIProvider | None, runs_on: tuple[str, AIProvider]
) -> None:
    """One overlay for every runner: sampling always, the model only when
    the agent pins one (``None`` follows the active model), on the provider
    that serves it (``None``: the active one)."""
    config = AIServiceConfig(
        provider=AIProvider.OLLAMA, model="active", temperature=0.7
    )
    agent = SimpleNamespace(
        temperature=0.1, max_tokens=300, model_id=model_id, provider=provider
    )

    laid = config.for_agent(agent)

    assert (laid.model, laid.provider) == runs_on
    assert (laid.temperature, laid.max_tokens) == (0.1, 300)


def test_with_no_agent_the_config_is_as_set() -> None:
    config = AIServiceConfig(model="active")

    assert config.for_agent(None) == config
