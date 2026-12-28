"""The ``pydantic-ai-slim`` extras an AI provider needs."""

import re

import pytest

from aegis.core.template_generator import TemplateGenerator
from tests.core._compose import render

# Reached over an OpenAI-compatible API, so by the OpenAI SDK.
OPENAI_COMPATIBLE = ["public", "pollinations", "openrouter", "llamacpp", "splash"]


@pytest.mark.parametrize(
    ("providers", "extras"),
    [
        *[([name], "openai") for name in OPENAI_COMPATIBLE],
        (["openai", "anthropic", "google"], "openai,anthropic,google"),
        (["public", "openai"], "openai"),
    ],
)
def test_the_extras_init_lists(
    monkeypatch: pytest.MonkeyPatch, providers: list[str], extras: str
) -> None:
    chosen = "aegis.cli.interactive.get_ai_{}_selection"
    monkeypatch.setattr(chosen.format("provider"), lambda _: providers)
    monkeypatch.setattr(chosen.format("framework"), lambda _: "pydantic-ai")
    generator = TemplateGenerator("test", [], selected_services=["ai"])
    assert _extras("\n".join(generator._get_ai_framework_deps())) == [extras]


@pytest.mark.parametrize(
    ("providers", "extras"),
    [
        ("anthropic", "anthropic,openai"),
        ("public", "openai"),
        ("anthropic,openai", "anthropic,openai"),
    ],
)
def test_the_openai_extra_ships_whatever_the_provider(
    providers: str, extras: str
) -> None:
    """The app's agent builder imports the OpenAI SDK for its
    OpenAI-compatible providers (``llm/agents.py``), so a stack on
    Anthropic alone needs it too; one that had it keeps its line."""
    ai = {"include_ai": True, "ai_framework": "pydantic-ai", "ai_providers": providers}
    assert _extras(render("pyproject.toml.jinja", **ai)) == [extras]


def _extras(text: str) -> list[str]:
    return re.findall(r"pydantic-ai-slim\[([^\]]+)\]", text)
