"""``ai providers`` prints its table, and ``ai add-provider`` saves the key
where the app keeps its secrets."""

import pytest

from app.core import secrets
from app.services.ai.domains.llm import provider_management
from tests._cli import invoke, printed
from tests._probe import answering
from tests._secret_settings import secret_settings, use_store

KEY = "sk-test-0123456789abcdef"


def test_ai_providers_prints_the_table() -> None:
    assert "Anthropic" in printed("ai", "providers")


def test_add_provider_saves_the_key_to_the_secrets_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With a writable store the key goes there (checked, audited, live),
    not into .env."""

    def refuse_env(updates: dict[str, str], env_path: object = None) -> None:
        raise AssertionError(f".env must not be written: {sorted(updates)}")

    monkeypatch.setattr(provider_management, "update_env_file", refuse_env)
    monkeypatch.setattr(
        provider_management, "get_existing_api_key", lambda *a, **k: None
    )
    monkeypatch.setattr(provider_management, "get_missing_dependency", lambda p: None)
    answering(monkeypatch, 200)
    store = use_store(monkeypatch)
    with secret_settings("OPENAI_API_KEY"):
        secrets.set_store(store)
        result = invoke(
            ["ai", "add-provider", "openai", "--no-set-default"], input=f"{KEY}\n"
        )

    assert result.exit_code == 0, result.output
    assert store.values == {"OPENAI_API_KEY": KEY}
    assert KEY not in result.output
