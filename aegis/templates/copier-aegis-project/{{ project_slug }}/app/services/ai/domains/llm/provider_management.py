"""
AI provider management utilities.

Provides functions for checking, installing, and configuring AI providers
at runtime, enabling users to dynamically add providers after project generation.
"""

from collections.abc import Callable
from functools import partial
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.core import secrets
from app.core.config import settings
from app.core.discovery import present
from app.core.secrets import Secret, probe
from app.services.ai.domains.llm.config import api_key_env
from app.services.ai.models import PROVIDERS, AIProvider, ProviderCapabilities
from app.services.ai.models.provider_names import (
    KEYLESS_PROVIDERS,
    LOCAL_PROVIDERS,
    provider_label,
)


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


# One cheap authenticated read per provider with a key worth checking:
# (url, headers for the key, statuses that mean "refused"). Google answers
# a bad key with 400.
KEY_CHECKS: dict[
    AIProvider, tuple[str, Callable[[str], dict[str, str]], tuple[int, ...]]
] = {
    AIProvider.OPENAI: ("https://api.openai.com/v1/models", _bearer, (401,)),
    AIProvider.ANTHROPIC: (
        "https://api.anthropic.com/v1/models",
        lambda key: {"x-api-key": key, "anthropic-version": "2023-06-01"},
        (401,),
    ),
    AIProvider.GOOGLE: (
        "https://generativelanguage.googleapis.com/v1beta/models",
        lambda key: {"x-goog-api-key": key},
        (400, 401),
    ),
    AIProvider.GROQ: ("https://api.groq.com/openai/v1/models", _bearer, (401,)),
    AIProvider.MISTRAL: ("https://api.mistral.ai/v1/models", _bearer, (401,)),
    AIProvider.COHERE: ("https://api.cohere.com/v1/models", _bearer, (401,)),
    AIProvider.OPENROUTER: ("https://openrouter.ai/api/v1/key", _bearer, (401,)),
}


async def _check_key(provider: AIProvider, key: str) -> None:
    url, headers, rejected = KEY_CHECKS[provider]
    await probe(url, headers=headers(key), rejected=rejected)


def _in_use(provider: AIProvider) -> bool:
    """Only the active provider's key is needed, and a keyless one's never."""
    return (
        str(settings.AI_PROVIDER) == provider.value
        and provider not in KEYLESS_PROVIDERS
    )


# Provider to pydantic-ai-slim extras mapping
# Note: mistral, cohere, ollama, public, and pollinations use the
# OpenAI-compatible API
# These three were maps of their own, keyed by provider name, and a test
# had to police each for completeness because nothing else would notice a
# gap. They are views over the one registry now: a provider describes
# itself once, and adding one cannot leave them behind.
PROVIDER_DEPENDENCIES: dict[str, str] = {
    p.value: spec.dependency for p, spec in PROVIDERS.items()
}

# The SDK module whose presence proves the dependency is installed.
PROVIDER_MODULE_CHECKS: dict[str, str] = {
    p.value: spec.module for p, spec in PROVIDERS.items()
}

# What proves it on LangChain, where the provider has a client of its own.
PROVIDER_LANGCHAIN_MODULES: dict[str, str] = {
    p.value: spec.langchain_module
    for p, spec in PROVIDERS.items()
    if spec.langchain_module
}

# Where a person goes to get a key. Absent for the keyless endpoints and
# for a local server, which is what "paid provider" means here.
PROVIDER_API_KEY_URLS: dict[str, str] = {
    p.value: spec.key_url for p, spec in PROVIDERS.items() if spec.key_url
}


def get_env_var_name(provider: str) -> str:
    """Get the environment variable name for a provider's API key.

    The provider registry names the variable, and ``api_key_env`` is the one
    place that reads it. Re-deriving it from the slug gets OpenRouter wrong
    (its key is ``OPEN_ROUTER_API_KEY``), so the settings surface reports the
    key missing while the model works.

    Args:
        provider: Provider name (e.g., "openai", "google")

    Returns:
        Environment variable name (e.g., "OPENAI_API_KEY", "GOOGLE_API_KEY")
    """
    try:
        return api_key_env(AIProvider(provider.lower()))
    except ValueError:
        # Not a registered provider — the slug convention is all there is.
        return f"{provider.upper()}_API_KEY"


def _importable(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ModuleNotFoundError, ValueError):
        return False


def check_provider_dependency_installed(provider: str) -> bool:
    """Check if the required dependency is installed for a provider.

    Uses importlib to check if the provider's SDK module, or its own
    LangChain client, can be found. A local provider's SDK ships with every
    stack: beside the inference component, what it needs is a chat model
    server. Every engine's is offered: picking one makes it the engine
    (``inference_engine_class``).

    Args:
        provider: Provider name to check

    Returns:
        True if the provider's dependency is installed, False otherwise
    """
    name = provider.lower()
    if name in LOCAL_PROVIDERS and present("app.components.inference"):
        from app.components.inference import inference_engine_class

        return inference_engine_class().SERVES
    modules = PROVIDER_MODULE_CHECKS.get(name), PROVIDER_LANGCHAIN_MODULES.get(name)
    return any(_importable(module) for module in modules if module)


# The keys the providers read, for the Secrets page (``app.core.secrets``).
# Derived from the registry, so a provider added there is declared with it.
SECRETS = tuple(
    Secret(
        spec.env_var,
        owner="AI",
        label=f"{provider_label(provider)} API key",
        needed=partial(_in_use, provider),
        offered=partial(check_provider_dependency_installed, provider.value),
        verify=partial(_check_key, provider) if provider in KEY_CHECKS else None,
    )
    for provider, spec in PROVIDERS.items()
    if spec.env_var in type(settings).model_fields
)


def get_missing_dependency(provider: str) -> str | None:
    """Return the dependency package name if not installed.

    Args:
        provider: Provider name to check

    Returns:
        Package name to install, or None if already installed
    """
    if check_provider_dependency_installed(provider):
        return None
    return PROVIDER_DEPENDENCIES.get(provider.lower())


def install_provider_dependency(provider: str) -> tuple[bool, str]:
    """Install the provider dependency using uv or pip.

    Attempts to use uv first (preferred), then falls back to pip if uv
    is not available or fails.

    Args:
        provider: Provider name to install dependency for

    Returns:
        Tuple of (success, message) indicating result
    """
    dependency = PROVIDER_DEPENDENCIES.get(provider.lower())
    if not dependency:
        return False, f"Unknown provider: {provider}"

    # Try uv first (preferred)
    try:
        result = subprocess.run(
            ["uv", "add", dependency],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            return True, f"Installed {dependency} with uv"
    except FileNotFoundError:
        # uv not available, will try pip
        pass
    except subprocess.TimeoutExpired:
        pass

    # Fall back to pip
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", dependency],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode == 0:
            return True, f"Installed {dependency} with pip"
        return False, f"Failed to install {dependency}: {result.stderr}"
    except subprocess.TimeoutExpired:
        return False, f"Installation timed out for {dependency}"
    except Exception as e:
        return False, f"Failed to install {dependency}: {e}"


def read_env_file(env_path: Path | None = None) -> dict[str, str]:
    """Read .env file and return key-value pairs.

    Parses the .env file, ignoring comments and blank lines.

    Args:
        env_path: Path to .env file, defaults to .env in current directory

    Returns:
        Dictionary of environment variable key-value pairs
    """
    if env_path is None:
        env_path = Path(".env")

    result: dict[str, str] = {}

    if not env_path.exists():
        return result

    with open(env_path) as f:
        for line in f:
            stripped = line.strip()
            # Skip empty lines and comments
            if not stripped or stripped.startswith("#"):
                continue
            # Parse key=value
            if "=" in stripped:
                key, _, value = stripped.partition("=")
                key = key.strip()
                value = value.strip()
                # Remove surrounding quotes if present
                if value and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                result[key] = value

    return result


def update_env_file(updates: dict[str, str], env_path: Path | None = None) -> None:
    """Update .env file with new values, preserving structure.

    Updates existing keys in place and appends new keys at the end.
    Preserves comments, blank lines, and formatting.

    Args:
        updates: Dictionary of key-value pairs to update/add
        env_path: Path to .env file, defaults to .env in current directory
    """
    if env_path is None:
        env_path = Path(".env")

    lines: list[str] = []
    updated_keys: set[str] = set()

    # Read existing file if it exists
    if env_path.exists():
        with open(env_path) as f:
            for line in f:
                stripped = line.strip()
                # Check if this is a key=value line (not comment)
                if "=" in stripped and not stripped.startswith("#"):
                    key = stripped.split("=", 1)[0].strip()
                    if key in updates:
                        # Replace with new value
                        lines.append(f"{key}={updates[key]}\n")
                        updated_keys.add(key)
                    else:
                        lines.append(line)
                else:
                    lines.append(line)

    # Add any new keys not already in the file
    for key, value in updates.items():
        if key not in updated_keys:
            # Add blank line before new keys if file doesn't end with one
            if lines and lines[-1].strip():
                lines.append("\n")
            lines.append(f"{key}={value}\n")

    # Write back
    with open(env_path, "w") as f:
        f.writelines(lines)


def get_existing_api_key(provider: str, env_path: Path | None = None) -> str | None:
    """Check if API key already exists in .env or environment.

    Checks both the .env file and current environment variables.

    Args:
        provider: Provider name to check
        env_path: Path to .env file, defaults to .env in current directory

    Returns:
        API key value if found, None otherwise
    """
    env_var_name = get_env_var_name(provider)

    # First check environment variables (takes precedence)
    env_value = os.environ.get(env_var_name)
    if env_value:
        return env_value

    # Then check .env file
    env_vars = read_env_file(env_path)
    return env_vars.get(env_var_name)


def get_provider_api_key_url(provider: str) -> str | None:
    """Get the URL where users can obtain an API key for a provider.

    Args:
        provider: Provider name

    Returns:
        URL string or None if not available
    """
    return PROVIDER_API_KEY_URLS.get(provider.lower())


def validate_provider_name(provider: str) -> AIProvider | None:
    """Validate and convert provider name string to AIProvider enum.

    Args:
        provider: Provider name string to validate

    Returns:
        AIProvider enum value if valid, None if invalid
    """
    try:
        return AIProvider(provider.lower())
    except ValueError:
        return None


def get_valid_provider_names() -> list[str]:
    """Get list of valid provider names.

    Returns:
        List of valid provider name strings
    """
    return [p.value for p in AIProvider]


def mask_api_key(api_key: str) -> str:
    """Mask an API key for safe display.

    Shows first 4 and last 4 characters, masks the rest.

    Args:
        api_key: Full API key string

    Returns:
        Masked API key (e.g., "sk-a***xyz")
    """
    if len(api_key) <= 8:
        return "*" * len(api_key)
    return f"{api_key[:4]}***{api_key[-3:]}"


__all__ = [
    "PROVIDER_DEPENDENCIES",
    "PROVIDER_API_KEY_URLS",
    "PROVIDER_MODULE_CHECKS",
    "get_env_var_name",
    "check_provider_dependency_installed",
    "get_missing_dependency",
    "install_provider_dependency",
    "read_env_file",
    "update_env_file",
    "get_existing_api_key",
    "get_provider_api_key_url",
    "validate_provider_name",
    "get_valid_provider_names",
    "mask_api_key",
]


class ProviderReadiness(BaseModel):
    """Whether one provider can be used right now, and why not."""

    model_config = ConfigDict(frozen=True)

    provider: AIProvider
    label: str
    installed: bool
    keyless: bool
    has_key: bool
    current: bool
    env_var: str | None
    key_url: str | None
    capabilities: ProviderCapabilities

    @property
    def status(self) -> str:
        """``not_installed``, ``needs_key`` or ``ready``."""
        if not self.installed:
            return "not_installed"
        if not self.keyless and not self.has_key:
            return "needs_key"
        return "ready"


async def provider_readiness(settings: Any) -> list[ProviderReadiness]:
    """Every provider, in declaration order, as it stands under ``settings``:
    the ``ai providers`` table and the Overseer's Providers page read this.
    Keys are read in one go through ``app.core.secrets`` (``.env``, then the
    secrets store)."""
    current = str(getattr(settings, "AI_PROVIDER", "") or "").lower()
    keys = await secrets.get_many(
        *(spec.env_var for spec in PROVIDERS.values()), source=settings
    )
    rows = []
    for provider, spec in PROVIDERS.items():
        keyless = provider in KEYLESS_PROVIDERS
        rows.append(
            ProviderReadiness(
                provider=provider,
                label=provider_label(provider),
                installed=check_provider_dependency_installed(provider.value),
                keyless=keyless,
                has_key=keyless or bool(keys.get(spec.env_var)),
                current=provider.value == current,
                env_var=None if keyless else spec.env_var,
                key_url=spec.key_url,
                capabilities=spec.capabilities,
            )
        )
    return rows


async def usable_providers(settings: Any) -> list[str]:
    """The providers this install can call right now: SDK installed, and
    keyed where a key is needed. The catalog's "usable" filter and the
    Overseer's Catalog read this."""
    return [
        r.provider.value
        for r in await provider_readiness(settings)
        if r.status == "ready"
    ]
