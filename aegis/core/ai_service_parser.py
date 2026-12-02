"""
AI service bracket-syntax parser.

R3 of the plugin system refactor: this module is now a thin shim around
the generic ``parse_options`` driven by the AI service's declarative
``options`` list (see ``aegis/core/services.py`` and
``aegis/core/option_spec.py``). The typed ``AIServiceConfig`` dataclass
is preserved for back-compat with existing callers that consume
``.framework`` / ``.backend`` / etc. directly.

New plugins do not need a parser module of their own — declaring
``options=[OptionSpec(...)]`` on ``PluginSpec`` is enough.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..constants import (
    AIFrameworks,
    AIProviders,
    AnswerKeys,
    StorageBackends,
)
from ..i18n import t
from .component_files import AI_PERSISTENCE, group_on
from .option_spec import (
    VariantConflictError,
    is_spec_with_options,
    multi_values,
    parse_options,
)
from .services import SERVICES, ai_inference, rag_embedder

# Re-exported for help-string callers (e.g. aegis/commands/init.py).
# These mirror the AI service spec's option choices and exist purely
# as a back-compat surface; the canonical source is SERVICES["ai"].options.
FRAMEWORKS = set(AIFrameworks.ALL)
BACKENDS = {StorageBackends.MEMORY, StorageBackends.SQLITE, StorageBackends.POSTGRES}
PROVIDERS = AIProviders.ALL


@dataclass
class AIServiceConfig:
    """Parsed AI service configuration (back-compat shape)."""

    framework: str
    backend: str
    providers: list[str]
    rag_enabled: bool = False
    voice_enabled: bool = False
    evals_enabled: bool = False
    embed_server: bool = False
    embed_in_process: bool = False


def parse_ai_service_config(service_string: str) -> AIServiceConfig:
    """Parse an ``ai[...]`` string into the legacy typed dataclass."""
    parsed = parse_options(service_string, SERVICES["ai"])
    if parsed.get("embed_server") and parsed.get("embed_in_process"):
        raise ValueError(
            f"{service_string}: embed_server or embed_in_process, not both."
        )
    return AIServiceConfig(
        framework=parsed["framework"],
        backend=parsed["backend"],
        providers=list(parsed["providers"]),
        rag_enabled=bool(parsed.get("rag", False)),
        voice_enabled=bool(parsed.get("voice", False)),
        evals_enabled=bool(parsed.get("evals", False)),
        embed_server=bool(parsed.get("embed_server", False)),
        embed_in_process=bool(parsed.get("embed_in_process", False)),
    )


def is_ai_service_with_options(service_string: str) -> bool:
    """True when ``service_string`` uses ``ai[...]`` bracket syntax."""
    s = service_string.strip()
    return s.startswith("ai[") and is_spec_with_options(s)


def embed_default(
    service: str, changes: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, bool]:
    """What ``add-service`` adds to ``changes`` for where RAG embeds: RAG
    turned on by this request embeds where a new stack's would
    (``rag_embeds_out``), unless the request says (``embed_server``,
    ``embed_in_process``); said either way, so an answer left by an AI
    service since removed is not kept. Nothing for RAG the project
    already has. VariantConflictError for ``embed_in_process`` where it
    embeds through a server: nothing here puts the model back."""
    asks_in_process = parse_ai_service_config(service).embed_in_process
    has_ai = answers.get(AnswerKeys.include_key(AnswerKeys.SERVICE_AI)) is True
    if has_ai and answers.get(AnswerKeys.AI_RAG):
        if asks_in_process and answers.get(AnswerKeys.AI_RAG_EMBED_SERVER):
            raise VariantConflictError(
                "ai[embed_in_process]: this project's RAG embeds through a "
                "server, and add-service does not move it back into the app."
            )
        return {}
    if changes.get(AnswerKeys.AI_RAG) is not True:
        return {}
    if AnswerKeys.AI_RAG_EMBED_SERVER in changes:
        return {}
    if asks_in_process:
        return {AnswerKeys.AI_RAG_EMBED_SERVER: False}
    now = {**answers, **changes}
    providers = multi_values(now.get(AnswerKeys.AI_PROVIDERS))
    return {AnswerKeys.AI_RAG_EMBED_SERVER: rag_embedder(providers, now) is not None}


def upgrade_inference(
    service: str, delta: Mapping[str, Any], answers: Mapping[str, Any]
) -> list[str]:
    """The inference component ``add-service`` brings to a project that
    has the AI service (``delta``: what the request changes):
    ``ai_inference`` of the providers it will have, and of a RAG this
    turns on or moves out of the app (``embed_server``), where the
    brackets alone name neither."""
    now = {**answers, **delta}
    moved = (AnswerKeys.AI_RAG, AnswerKeys.AI_RAG_EMBED_SERVER)
    rag = (
        now.get(AnswerKeys.AI_RAG) is True
        and any(delta.get(key) is True for key in moved)
        and not parse_ai_service_config(service).embed_in_process
    )
    return ai_inference(multi_values(now.get(AnswerKeys.AI_PROVIDERS)), rag)


def evals_rule(answers: Mapping[str, Any]) -> str | None:
    """Why these answers cannot have the eval harness, or None: it scores
    Pydantic AI's tool events and scripts a turn with its ``FunctionModel``,
    which LangChain has neither of, and keeps its datasets and runs as
    rows, which the memory backend has nowhere to put."""
    if not group_on(AnswerKeys.AI_EVALS, answers):
        return None
    framework = answers.get(AnswerKeys.AI_FRAMEWORK, AIFrameworks.PYDANTIC_AI)
    if framework != AIFrameworks.PYDANTIC_AI:
        return t("validation.evals_needs_pydantic_ai", framework=framework)
    if not group_on(AI_PERSISTENCE, answers):
        return t("validation.evals_needs_database")
    return None
