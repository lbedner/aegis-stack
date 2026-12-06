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
    it. ``NoEngine`` where the component runs no chat model server."""
    from app.core.config import settings

    name = name or settings.INFERENCE_ENGINE
    return NoEngine if name == NoEngine.NAME else ENGINES[name]


def get_inference_engine(name: str | None = None) -> BaseInferenceEngine:
    """``inference_engine_class``'s engine, at its configured URL."""
    return inference_engine_class(name)()
