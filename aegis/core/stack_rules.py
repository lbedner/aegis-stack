"""The rules between a stack's parts, of plain values: what the AI service
brings and embeds with, the engine a local provider needs, what the eval
harness needs, and the database a persistent choice brings.

Nothing here reads a spec's files or the CLI, so the generated app checks
a selection with this same code (``aegis.core.stack_menu_file`` copies it
into ``app/core/stack_menu``); the registry comes from ``catalog``, read
where a function needs it.
"""

from collections.abc import Callable, Mapping
from typing import Any

from ..constants import (
    AIFrameworks,
    AIProviders,
    AnswerKeys,
    ComponentNames,
    InferenceEmbeddings,
    InferenceEngines,
    InferenceHearing,
    InferenceSpeech,
    StorageBackends,
)
from ..i18n import t
from .option_spec import answer_on, multi_values, parse_options


def persisted(backend_key: str) -> Callable[[Mapping[str, Any]], bool]:
    """Whether the backend under ``backend_key`` keeps rows: any but memory."""
    return lambda answers: (
        (answers.get(backend_key) or StorageBackends.MEMORY) != StorageBackends.MEMORY
    )


def on_pydantic_ai(answers: Mapping[str, Any]) -> bool:
    """Whether the AI runs on Pydantic AI, as it does unless told: LangChain
    does not install the package."""
    framework = answers.get(AnswerKeys.AI_FRAMEWORK, AIFrameworks.PYDANTIC_AI)
    return framework == AIFrameworks.PYDANTIC_AI


def backend_database(backend: str) -> list[str]:
    """The database a persistent backend (the scheduler's, AI storage)
    keeps its rows in; memory brings none."""
    if backend == StorageBackends.MEMORY:
        return []
    return [f"{ComponentNames.DATABASE}[{backend}]"]


def engine_database(engine: str | None) -> list[str]:
    """The database a named auth engine asks for."""
    return [f"{ComponentNames.DATABASE}[{engine}]"] if engine else []


def _own_engine(providers: list[str]) -> list[str]:
    """The engine a chosen local provider other than Ollama's needs, the
    one of its name (llama.cpp, Splash); none where there is no such
    provider."""
    named = [e for e in InferenceEngines.ALL if e != InferenceEngines.OLLAMA]
    return [e for e in named if e in providers][:1]


def ai_inference(providers: list[str], rag: bool) -> list[str]:
    """The inference component the AI service brings. A local provider
    brings its engine of the same name (on the host, unless
    inference[docker] says otherwise); Ollama, the default engine, leaves
    the brackets off so the placement is still asked. A RAG that embeds
    out of the app (``rag``) brings the embeddings server where nothing
    else embeds: no OpenAI key, no Ollama. That is the whole component,
    with no chat server, beside a hosted provider."""
    engine = _own_engine(providers)
    ollama = AIProviders.OLLAMA in providers and not engine
    if rag and not rag_embeds_out(providers, ollama):
        axes = [*(engine or [InferenceEngines.NONE]), InferenceEmbeddings.EMBEDDINGS]
        return [f"{ComponentNames.INFERENCE}[{','.join(axes)}]"]
    if engine:
        return [f"{ComponentNames.INFERENCE}[{engine[0]}]"]
    return [ComponentNames.INFERENCE] if ollama else []


def brought_inference(parsed: dict[str, Any]) -> list[str]:
    """``ai_inference``, of the service's parsed brackets."""
    rag = bool(parsed.get("rag")) and not parsed.get("embed_in_process")
    return ai_inference(list(parsed.get("providers") or []), rag)


def inference_embeds(has: bool, engine: str, embeddings: str) -> bool:
    """The inference component (``has`` it) has a server that embeds:
    Ollama as its engine, or its embeddings server."""
    return has and (
        engine == InferenceEngines.OLLAMA or embeddings != InferenceEmbeddings.NONE
    )


def answers_embed(answers: dict[str, Any]) -> bool:
    """``inference_embeds``, of a project's answers."""
    return inference_embeds(
        answer_on(answers, AnswerKeys.INFERENCE),
        answers.get(AnswerKeys.INFERENCE_ENGINE, InferenceEngines.DEFAULT),
        answers.get(AnswerKeys.INFERENCE_EMBEDDINGS, InferenceEmbeddings.NONE),
    )


def rag_embeds_out(providers: list[str], served: bool) -> bool:
    """Whether a new RAG has something outside the app's process to embed
    with: the stack's own server where one embeds (``served``:
    ``inference_embeds``), or OpenAI where that is a chat provider, whose
    key it then has. Where neither, it brings the embeddings server
    (``ai_inference``)."""
    return served or AIProviders.OPENAI in providers


def rag_embedder(providers: list[str], answers: Mapping[str, Any]) -> str | None:
    """What a new RAG embeds with unless told to keep the model in the
    app: the inference component's embeddings server or Ollama (the one
    in ``answers``, else the one ``ai_inference`` brings), else OpenAI
    where that is a chat provider. None where the stack has a component
    with neither and no OpenAI: the model stays in the app."""
    if not answer_on(answers, AnswerKeys.INFERENCE):
        for brought in ai_inference(providers, True):
            answers = {
                AnswerKeys.INFERENCE: True,
                **component_option_answers(brought, providers),
            }
    if answer_on(answers, AnswerKeys.INFERENCE):
        embeddings = answers.get(
            AnswerKeys.INFERENCE_EMBEDDINGS, InferenceEmbeddings.NONE
        )
        if embeddings != InferenceEmbeddings.NONE:
            return InferenceEmbeddings.EMBEDDINGS
        engine = answers.get(AnswerKeys.INFERENCE_ENGINE, InferenceEngines.DEFAULT)
        if engine == InferenceEngines.OLLAMA:
            return AIProviders.OLLAMA
    return AIProviders.OPENAI if AIProviders.OPENAI in providers else None


def embedder_rule(answers: Mapping[str, Any]) -> str | None:
    """Why these answers leave RAG nothing to embed with, or None: it is
    set to embed through a server, and the stack has neither a server
    that embeds (``answers_embed``) nor OpenAI among its chat providers."""
    out = answers.get(AnswerKeys.AI_RAG) and answers.get(AnswerKeys.AI_RAG_EMBED_SERVER)
    if not out or not answer_on(answers, AnswerKeys.include_key(AnswerKeys.SERVICE_AI)):
        return None
    providers = multi_values(answers.get(AnswerKeys.AI_PROVIDERS))
    if rag_embeds_out(providers, answers_embed(dict(answers))):
        return None
    return t("validation.rag_no_embedder")


def stranded(before: Mapping[str, Any], after: Mapping[str, Any]) -> str | None:
    """``embedder_rule`` of ``after``, where a change makes it so: a
    project that was already without an embedder is not refused for it."""
    return None if embedder_rule(before) else embedder_rule(after)


def inference_engine(component: str, providers: list[str]) -> str:
    """The engine an ``inference[...]`` runs: the one its brackets name,
    else the one a chosen local provider needs (``inference[docker]``
    beside ``ai[llamacpp]`` is llama.cpp), else the default."""
    named = component.partition("[")[2].rstrip("]").split(",")
    for engine in named:
        if engine.strip() in InferenceEngines.CHOICES:
            return engine.strip()
    return (_own_engine(providers) or [InferenceEngines.DEFAULT])[0]


def idle_inference_rule(answers: Mapping[str, Any]) -> str | None:
    """Why an inference component runs nothing, or None: no chat server
    (``no_chat``) and no speech, hearing or embeddings server beside it."""
    if answers.get(AnswerKeys.INFERENCE_ENGINE) != InferenceEngines.NONE:
        return None
    others = {
        AnswerKeys.INFERENCE_SPEECH: InferenceSpeech.NONE,
        AnswerKeys.INFERENCE_HEARING: InferenceHearing.NONE,
        AnswerKeys.INFERENCE_EMBEDDINGS: InferenceEmbeddings.NONE,
    }
    if any(answers.get(key, none) != none for key, none in others.items()):
        return None
    return t("validation.inference_runs_nothing")


def local_engine_rule(providers: list[str], engine: str) -> str | None:
    """A local AI provider chats with the inference engine of its name, so
    ``ai[llamacpp]`` beside an Ollama engine has nothing to talk to."""
    wrong = sorted(AIProviders.LOCAL & set(providers) - {engine})
    if not wrong:
        return None
    return t(
        "validation.local_provider_engine", providers=", ".join(wrong), engine=engine
    )


def component_option_answers(
    component: str, providers: list[str] | None = None
) -> dict[str, str]:
    """The answers a component's options record, from ``name[values]``
    (defaults for any option not given); empty for one without options.
    The inference engine not named is the one a local AI provider among
    ``providers`` needs, and the placement also decides ``ollama_mode``,
    which templates read. Raises ``ValueError`` on a value the spec does
    not offer."""
    from .catalog import COMPONENTS

    spec = COMPONENTS.get(component.partition("[")[0])
    if spec is None or not spec.options:
        return {}
    parsed = parse_options(component, spec)
    answers = {
        opt.answer_key: parsed[opt.name] for opt in spec.options if opt.answer_key
    }
    if spec.name == ComponentNames.INFERENCE:
        answers[AnswerKeys.INFERENCE_ENGINE] = inference_engine(
            component, providers or []
        )
        answers[AnswerKeys.OLLAMA_MODE] = parsed["placement"]
    return answers


def inference_answers(components: list[str], providers: list[str]) -> dict[str, Any]:
    """The inference component among ``components`` as a project's
    answers would hold it (``component_option_answers``), or none."""
    for found in components:
        if found.partition("[")[0] == ComponentNames.INFERENCE:
            return {
                AnswerKeys.INFERENCE: True,
                **component_option_answers(found, providers),
            }
    return {}


def embed_place_rule(parsed: Mapping[str, Any]) -> str | None:
    """RAG embeds through a server or in the app, never both."""
    if parsed.get("embed_server") and parsed.get("embed_in_process"):
        return "embed_server or embed_in_process, not both."
    return None


def evals_rule(answers: Mapping[str, Any]) -> str | None:
    """Why these answers cannot have the eval harness, or None: it scores
    Pydantic AI's tool events and scripts a turn with its ``FunctionModel``,
    which LangChain has neither of, and keeps its datasets and runs as
    rows, which the memory backend has nowhere to put."""
    if not answer_on(answers, AnswerKeys.AI_EVALS):
        return None
    if not on_pydantic_ai(answers):
        framework = answers[AnswerKeys.AI_FRAMEWORK]
        return t("validation.evals_needs_pydantic_ai", framework=framework)
    if not persisted(AnswerKeys.AI_BACKEND)(answers):
        return t("validation.evals_needs_database")
    return None
