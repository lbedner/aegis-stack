"""The ``rag`` Typer app, and what every command needs.

The app object lives here rather than in ``__init__`` so a command
module can import it without importing its siblings.
"""

from pathlib import Path

import typer

from app.cli import theme
from app.core.config import settings
from app.i18n import lazy_t, t
from app.services.rag.config import get_rag_service as get_rag_service
from app.services.rag.embedders import Embedder

app = typer.Typer(help=lazy_t("rag.help"))
console = theme.console()


def format_duration(ms: float) -> str:
    """Format milliseconds into human-readable duration."""
    seconds = ms / 1000
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    remaining_seconds = seconds % 60
    if minutes < 60:
        return f"{minutes}m {remaining_seconds:.0f}s"
    hours = int(minutes // 60)
    remaining_minutes = minutes % 60
    return f"{hours}h {remaining_minutes}m"


def _get_model_cache_path() -> Path:
    """Get the path where embedding model would be cached."""
    if settings.RAG_MODEL_CACHE_DIR:
        return Path(settings.RAG_MODEL_CACHE_DIR)
    # Default HuggingFace cache location
    return Path.home() / ".cache" / "huggingface" / "hub"


def embedder() -> Embedder:
    """Who embeds, by the settings."""
    return get_rag_service().config.embedder


async def ensure_ready() -> None:
    """The embedder ready before a command embeds: a local model is
    downloaded when it is not here; a server that does not answer, lacks
    the model or has no key is said, and the command ends."""
    if problem := await get_rag_service().vectorstore.problem():
        console.print(f"\n[{theme.ERROR}]{t('shared.error')}[/] {problem}")
        raise typer.Exit(code=1)
    if embedder().in_process:
        _ensure_model_ready()


def _is_model_cached() -> bool:
    """Check if the embedding model is already downloaded."""
    model_name = embedder().model
    cache_path = _get_model_cache_path()

    # sentence-transformers caches models in hub/models--{org}--{model}
    model_dir_name = f"models--{model_name.replace('/', '--')}"
    model_path = cache_path / model_dir_name

    # Check if model directory exists and has content
    return model_path.exists() and any(model_path.iterdir())


def _ensure_model_ready() -> None:
    """The local model, downloaded when it is not cached."""
    if _is_model_cached():
        return

    model_name = embedder().model
    cache_dir = settings.RAG_MODEL_CACHE_DIR

    console.print()
    console.print(f"[{theme.WARNING}]{t('rag.model_not_found')}[/]")
    console.print(f"[dim]{t('rag.model_info', model=model_name)}[/dim]")
    console.print()

    try:
        from sentence_transformers import SentenceTransformer

        console.print(f"[{theme.ACCENT}]{t('rag.downloading_model')}[/]")
        console.print()  # Blank line before tqdm progress bars

        if cache_dir:
            SentenceTransformer(model_name, cache_folder=cache_dir)
        else:
            SentenceTransformer(model_name)

        console.print()  # Blank line after progress bars
        console.print(f"[{theme.ACCENT}]{t('rag.model_downloaded')}[/]")
        console.print()
    except Exception as e:
        console.print(f"[{theme.ERROR}]{t('rag.model_download_failed', error=e)}[/]")
        console.print(f"[dim]{t('rag.model_download_hint')}[/dim]")
        raise typer.Exit(code=1)
