"""The AI and speech provider keys a test run never reads (``conftest``)."""

PROVIDER_KEY_ENV_VARS: tuple[str, ...] = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GOOGLE_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "COHERE_API_KEY",
    "OLLAMA_API_KEY",
    "LLAMACPP_API_KEY",
    "SPLASH_API_KEY",
    "LLM7_API_KEY",
    "POLLINATIONS_API_KEY",
    "OPEN_ROUTER_API_KEY",
)
