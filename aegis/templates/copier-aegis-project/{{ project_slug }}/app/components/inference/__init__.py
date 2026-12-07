"""Local model serving: the engine behind one interface (``engine``), its
activity tracker, and the sampler that reads it."""

from app.components.inference.engine import BaseInferenceEngine, NoEngine
from app.components.inference.llamacpp import LlamaCppEngine
from app.components.inference.ollama import OllamaEngine
from app.components.inference.splash import SplashEngine

# Engines by their ``inference[<engine>]`` name.
ENGINES: dict[str, type[BaseInferenceEngine]] = {
    e.NAME: e for e in (OllamaEngine, LlamaCppEngine, SplashEngine)
}


def inference_engine_class(name: str | None = None) -> type[BaseInferenceEngine]:
    """This app's inference engine, or the one called ``name`` (each local
    AI provider is named as its engine is): what it is, without reaching
    it. The app's is the picked model's engine (``AI_PROVIDER``, a local
    provider), ``INFERENCE_ENGINE`` while a cloud model is picked; ``NoEngine``
    where the component runs no chat model server."""
    from app.core.config import settings

    if name is None:
        name = settings.INFERENCE_ENGINE
        picked = getattr(settings, "AI_PROVIDER", None)  # none without ai
        if name != NoEngine.NAME and picked in ENGINES:
            name = picked
    return NoEngine if name == NoEngine.NAME else ENGINES[name]


def get_inference_engine(name: str | None = None) -> BaseInferenceEngine:
    """``inference_engine_class``'s engine, at its configured URL."""
    return inference_engine_class(name)()
