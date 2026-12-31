"""Self-ontology of the Aegis Stack generator: specs, templates, and docs."""

from .build import build
from .model import (
    SCHEMA_VERSION,
    Edge,
    EdgeKind,
    GeneratorModel,
    Kind,
    Node,
    node_id,
)

__all__ = [
    "SCHEMA_VERSION",
    "Edge",
    "EdgeKind",
    "GeneratorModel",
    "Kind",
    "Node",
    "build",
    "node_id",
]
