"""The embeddings server the inference component runs, as a health status:
up or down, and the model it holds. It rides the inference check
(``health_inference``) as a sub-component, as the speech server does.
"""

from app.core import embeddings_server
from app.core.embeddings_server import EmbeddingsServerReading

from .health_speech import server_health
from .models import ComponentStatus, ComponentStatusType


def _said(reading: EmbeddingsServerReading) -> tuple[ComponentStatusType, str]:
    """The status a reading is, and the line that says it."""
    if not reading.available:
        return ComponentStatusType.UNHEALTHY, "Embeddings server not reachable"
    if not reading.models:
        return (
            ComponentStatusType.WARNING,
            "Embeddings server running but no models installed",
        )
    held = ", ".join(reading.models)
    return ComponentStatusType.HEALTHY, f"{embeddings_server.NAME} • {held}"


async def check_embeddings_health() -> ComponentStatus | None:
    """The embeddings server at EMBEDDINGS_BASE_URL now, as a health
    status; None where none is set."""
    return await server_health(embeddings_server, _said)
