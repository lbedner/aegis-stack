"""Tests for AI provider management utilities."""

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.services.ai.domains.llm import provider_management
from app.services.ai.domains.llm.provider_management import (
    PROVIDER_API_KEY_URLS,
    PROVIDER_DEPENDENCIES,
    PROVIDER_LANGCHAIN_MODULES,
    PROVIDER_MODULE_CHECKS,
    check_provider_dependency_installed,
    get_env_var_name,
    get_existing_api_key,
    get_missing_dependency,
    get_provider_api_key_url,
    get_valid_provider_names,
    mask_api_key,
    read_env_file,
    update_env_file,
    validate_provider_name,
)
from app.services.ai.models import PROVIDERS, AIProvider


@pytest.fixture(autouse=True)
def _elsewhere(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Away from the project's own ``.env``, which is written when no other
    is named: one stray line in it and the app does not start."""
    monkeypatch.chdir(tmp_path_factory.mktemp("elsewhere"))


class TestProviderDependencies:
    """Tests for provider dependency mappings."""

    def test_all_providers_have_dependencies(self) -> None:
        """All AIProvider enum values should have dependency mappings."""
        for provider in AIProvider:
            assert provider.value in PROVIDER_DEPENDENCIES, (
                f"Provider {provider.value} missing from PROVIDER_DEPENDENCIES"
            )

    def test_all_providers_have_module_checks(self) -> None:
        """All AIProvider enum values should have module check mappings."""
        for provider in AIProvider:
            assert provider.value in PROVIDER_MODULE_CHECKS, (
                f"Provider {provider.value} missing from PROVIDER_MODULE_CHECKS"
            )

    def test_dependency_format(self) -> None:
        """All dependencies should be valid package specifiers."""
        for provider, dependency in PROVIDER_DEPENDENCIES.items():
            assert "pydantic-ai-slim" in dependency, (
                f"Dependency for {provider} should be pydantic-ai-slim package"
            )
            assert "[" in dependency and "]" in dependency, (
                f"Dependency for {provider} should specify an extra"
            )


class TestCheckProviderDependencyInstalled:
    """Tests for dependency checking function."""

    @pytest.mark.parametrize(
        ("found", "installed"),
        [
            ({"return_value": MagicMock()}, True),
            ({"return_value": None}, False),
            ({"side_effect": ModuleNotFoundError("No module")}, False),
        ],
    )
    def test_a_provider_is_installed_where_its_sdk_is_found(
        self, found: dict[str, Any], installed: bool
    ) -> None:
        with patch("importlib.util.find_spec", **found) as find_spec:
            assert check_provider_dependency_installed("openai") is installed

        find_spec.assert_called_once_with("openai")

    def test_unknown_provider(self) -> None:
        """Returns False for unknown provider names."""
        assert check_provider_dependency_installed("unknown_provider") is False
        assert check_provider_dependency_installed("") is False

    def test_a_provider_with_its_own_langchain_client_needs_no_openai_sdk(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On LangChain, Mistral's package brings no OpenAI SDK."""
        monkeypatch.setitem(PROVIDER_MODULE_CHECKS, "mistral", "no_such_sdk")
        monkeypatch.setitem(PROVIDER_LANGCHAIN_MODULES, "mistral", "no_such_client")
        assert check_provider_dependency_installed("mistral") is False
        monkeypatch.setitem(PROVIDER_LANGCHAIN_MODULES, "mistral", "json")
        assert check_provider_dependency_installed("mistral") is True


def test_every_local_engine_is_installed_where_the_app_serves_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Its SDK ships with every stack; what it needs is a chat server. Any
    engine's model can be picked (the pick makes it the engine), so each
    is offered, not only ``INFERENCE_ENGINE``'s; with no chat server none."""
    pytest.importorskip("app.components.inference")
    from app.core.config import settings
    from tests._fake_ollama import no_chat

    monkeypatch.setattr(settings, "INFERENCE_ENGINE", "llamacpp")
    assert all(map(check_provider_dependency_installed, ["llamacpp", "splash"]))
    no_chat(monkeypatch)
    assert not check_provider_dependency_installed("llamacpp")


@pytest.mark.parametrize(
    ("picked", "engine"),
    [("splash", "splash"), ("llamacpp", "llamacpp"), ("openai", "ollama")],
)
def test_the_engine_is_the_one_the_picked_model_runs_on(
    monkeypatch: pytest.MonkeyPatch, picked: str, engine: str
) -> None:
    """A local model picked in the chat makes its engine the app's: the
    switch is the picker, not ``.env``. A cloud model leaves
    ``INFERENCE_ENGINE`` the engine; with no chat server it stays none."""
    inference = pytest.importorskip("app.components.inference")
    from app.core.config import settings
    from tests._fake_ollama import no_chat

    monkeypatch.setattr(settings, "INFERENCE_ENGINE", "ollama")
    monkeypatch.setattr(settings, "AI_PROVIDER", picked)
    assert inference.get_inference_engine().NAME == engine
    no_chat(monkeypatch)
    assert not inference.get_inference_engine().SERVES


@pytest.mark.parametrize(
    ("installed", "missing"), [(False, "pydantic-ai-slim[google]"), (True, None)]
)
def test_a_missing_dependency_is_named_by_what_to_install(
    monkeypatch: pytest.MonkeyPatch, installed: bool, missing: str | None
) -> None:
    monkeypatch.setattr(
        provider_management, "check_provider_dependency_installed", lambda p: installed
    )

    assert get_missing_dependency("google") == missing


class TestEnvFileOperations:
    """Tests for .env file reading and writing."""

    def test_read_env_file(self, tmp_path: Path) -> None:
        """Read .env file correctly parses key-value pairs."""
        env_file = tmp_path / ".env"
        env_file.write_text(
            """# Comment line
API_KEY=secret123
DEBUG=true
EMPTY=

# Another comment
WITH_QUOTES="quoted value"
"""
        )

        result = read_env_file(env_file)

        assert result["API_KEY"] == "secret123"
        assert result["DEBUG"] == "true"
        assert result["EMPTY"] == ""
        assert result["WITH_QUOTES"] == "quoted value"
        assert "Comment" not in str(result.keys())

    def test_read_env_file_not_exists(self, tmp_path: Path) -> None:
        """Returns empty dict when .env file doesn't exist."""
        env_file = tmp_path / ".env"
        result = read_env_file(env_file)
        assert result == {}

    @pytest.mark.parametrize(
        ("held", "updates", "left"),
        [
            (None, {"NEW": "value"}, "NEW=value\n"),
            (
                "# Important\nKEPT=1\nKEY=old\n",
                {"KEY": "new"},
                "# Important\nKEPT=1\nKEY=new\n",
            ),
            ("# Important\nKEPT=1\n", {"NEW": "2"}, "# Important\nKEPT=1\n\nNEW=2\n"),
        ],
        ids=["no file yet", "a key it has", "one it has not"],
    )
    def test_an_update_leaves_the_rest_as_it_was(
        self, tmp_path: Path, held: str | None, updates: dict[str, str], left: str
    ) -> None:
        env_file = tmp_path / ".env"
        if held is not None:
            env_file.write_text(held)

        update_env_file(updates, env_file)

        assert env_file.read_text() == left


@pytest.mark.parametrize(
    ("in_file", "in_environment", "found"),
    [
        ("OPENAI_API_KEY=file-key\n", None, "file-key"),
        ("OPENAI_API_KEY=file-key\n", "env-key", "env-key"),
        ("", None, None),
    ],
)
def test_a_key_is_read_from_the_environment_then_the_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    in_file: str,
    in_environment: str | None,
    found: str | None,
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(in_file)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    if in_environment:
        monkeypatch.setenv("OPENAI_API_KEY", in_environment)

    assert get_existing_api_key("openai", env_file) == found


class TestGetEnvVarName:
    """Tests for environment variable name generation."""

    def test_a_key_is_read_under_its_providers_own_name(self) -> None:
        """Public: it is what a person writes in ``.env``."""
        assert [get_env_var_name(p) for p in ("openai", "anthropic", "google")] == [
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "GOOGLE_API_KEY",
        ]

    def test_every_provider_matches_the_registry(self) -> None:
        """The registry names the variable; nothing may re-derive it.

        OpenRouter's key is OPEN_ROUTER_API_KEY, not the upper-cased slug —
        deriving it reports the key missing while the model works.
        """
        from app.services.ai.domains.llm.config import api_key_env
        from app.services.ai.models import AIProvider

        mismatched = {
            provider.value: (get_env_var_name(provider.value), api_key_env(provider))
            for provider in AIProvider
            if get_env_var_name(provider.value) != api_key_env(provider)
        }
        assert not mismatched, f"resolved name disagrees with registry: {mismatched}"


class TestProviderApiKeyUrls:
    """Tests for API key URL lookups."""

    def test_all_paid_providers_have_urls(self) -> None:
        """All paid providers should have API key URLs."""
        from app.services.ai.models.provider_names import KEYLESS_PROVIDERS

        for provider in AIProvider:
            if provider not in KEYLESS_PROVIDERS:
                url = get_provider_api_key_url(provider.value)
                assert url is not None, f"Provider {provider.value} missing API key URL"
                assert url.startswith("https://"), (
                    f"URL for {provider.value} should be HTTPS"
                )

    def test_local_providers_have_no_url(self) -> None:
        """LOCAL providers (PUBLIC, OLLAMA) don't need API key URLs."""
        # These providers don't require API keys
        assert PROVIDER_API_KEY_URLS.get("public") is None
        assert PROVIDER_API_KEY_URLS.get("ollama") is None


def test_a_provider_is_known_by_its_name_in_any_case() -> None:
    names = get_valid_provider_names()

    assert sorted(names) == sorted(p.value for p in AIProvider)
    for name in (*names, *map(str.upper, names), "OpenAI"):
        assert validate_provider_name(name) == AIProvider(name.lower())
    for name in ("invalid", "", "unknown_provider"):
        assert validate_provider_name(name) is None


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        ("sk-1234567890abcdef", "sk-1***def"),
        # Too short to show any of it.
        ("12345678", "********"),
        ("abc", "***"),
        ("", ""),
    ],
)
def test_a_key_is_shown_by_its_ends_alone(key: str, shown: str) -> None:
    assert mask_api_key(key) == shown


class TestProviderReadiness:
    """One answer to "can this provider be used right now", shared by the
    CLI's ``ai providers`` table and the Overseer's AI > Providers page."""

    @pytest.fixture(autouse=True)
    def installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Every SDK present, so the key is the only variable."""
        monkeypatch.setattr(
            provider_management, "check_provider_dependency_installed", lambda p: True
        )

    async def _rows(self, **env: str | None) -> dict[str, Any]:
        from types import SimpleNamespace

        from app.services.ai.domains.llm.provider_management import provider_readiness

        keys = {spec.env_var: None for spec in PROVIDERS.values()} | env
        settings = SimpleNamespace(AI_PROVIDER="anthropic", **keys)
        return {r.provider.value: r for r in await provider_readiness(settings)}

    async def test_a_keyed_provider_is_ready_only_with_its_key(self) -> None:
        rows = await self._rows(ANTHROPIC_API_KEY="sk-ant-x")
        assert rows["anthropic"].status == "ready" and rows["anthropic"].current
        assert rows["openai"].status == "needs_key"

    async def test_a_missing_sdk_is_not_installed_whatever_the_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            provider_management, "check_provider_dependency_installed", lambda p: False
        )
        assert (await self._rows(ANTHROPIC_API_KEY="sk-ant-x"))["anthropic"].status == (
            "not_installed"
        )

    async def test_keyless_endpoints_never_need_a_key(self) -> None:
        rows = await self._rows()
        for name in ("public", "pollinations", "ollama"):
            assert rows[name].keyless and rows[name].status != "needs_key"

    async def test_names_read_like_the_brands(self) -> None:
        rows = await self._rows()
        assert rows["openai"].label == "OpenAI" and rows["public"].label == "LLM7.io"
        assert rows["anthropic"].label == "Anthropic"
